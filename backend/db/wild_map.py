"""WILD MAP (Open Country, the look spike, 2026-10-05): the LAND of a wild place, for the outdoor renderer.

The sibling of db/tier3_map_generator: where a town gets its 1 m heightmap from its facts, a wild place (a
landmark that hosts its point's place, or a landmark-less point's own `{point}_scene`) gets one here, with the
LAYOUT the renderer stands on it -- the roads that run through, the track to the door, the worn paths, the water,
the cliff edge, the tree stands, the rocks, the building's exterior and what stands on the horizon.

THE CONTRACT (the plan's "SPIKE CONTRACT", binding):

  The frame is the interior tier's own: x = east, z = south (map north = -z), metres. A Room polygon's (x, y)
  is (x, z) here. The wild room's centre is the HOST's anchor (a landmark's door step; a point scene's centre).
  y = 0 is the host's PAD (the landmark's ground floor; the point's centre); terrain heights are metres from it.

  terrain      {url, side 600, cell 1.0, origin [x0, z0], far}: sample (i, j) stands at (x0 + j, z0 + i); the
               file is row-major float32 little-endian, rows run +z. `far` (an addition) says how the client's far
               ring meets the outer blend ring: {y0, grad [gx, gz], raster_elev, v_scale, h_scale}: the far
               land's level at the centre and its fall per metre, and the world raster's height at the host
               with the metres per raster unit up (v_scale) and across (h_scale), so y = y0 + (h - raster_elev)
               * v_scale meets the edge of this map.
  wild_layout  {version, biome, kind, center, heart, sea_level, roads, paths, water, cliff, stands, rocks,
               landmark, silhouettes, cover} -- plus `arrivals` (where each road and the track come in) and
               `far`. See the plan for every field; the additions are named where they are built below.

SCALE (S1): one world map unit is 500 m (travel_routing's distance_km = d * 0.5). A road's polyline is in map
units; it is turned into local metres about the host's world anchor (the Structure's (x, y) is its own
(local_x, local_y)). A raster height unit is taken as V_SCALE metres (the setting's CLIFF_H of 6 units is a
30 m cliff); the heightmap's own relief comes from the biome's bands, scaled by the facts.

LANDFORMS, from the point's facts (blob.setting; an old world's from the biome table and crc32 bearings, as
open_country.scene_meta keeps them -- the water's bearing is ALWAYS scene_meta's, so the `scene` payload and
this map agree):
  * relief: fractal noise in the biome's band (Hills 22-45 m, Mountainside 80-150 m, Plains 2.5-6 m...), a
    regional fall toward the aspect, a crown on a hilltop; normalised so the band is met, never left to chance;
  * a CLIFF coast: a 30-90 m sheer face (S4: scaled by the place's elevation) along the coast bearing, with
    ledges, a talus apron at its foot and the sea there; a BEACH: a gentle ramp to the surf with dunes behind;
    a SHORE: a shingle bank; a LAKE: a low reedy margin;
  * a RIVER: a channel of the stored width along its bearing, with banks, a floodplain, and a ford where a
    road crosses; FEN pools in a wetland;
  * the outer BLEND RING (200-290 m from the centre) takes the land to the far plane, so nothing shears;
  * the road beds, the track and the landmark's pad are stamped flat across.

DETERMINISTIC: every draw is keyed on crc32 of the host id (siting.unit, or a numpy Generator seeded by one),
never `random`. The map and the layout are built together and cached in world_paths.tier3_dir() as
`{host_id}_wild.bin` and `{host_id}_wild.json` (VERSION in the json: a stale cache is rebuilt).
"""
import json
import math
import os
import sys
import threading
import weakref
import zlib

import numpy as np

from db.siting import unit as _unit

# 8: S3b lowland built landmarks (kiln, outpost, hideout) and the four branch kinds
# 9: bug 10-30: low-country world roads bend; a road the coast cuts follows the shore; tracks go round fences
#    to their gates (every cached map of an older version is rebuilt on its next entry)
VERSION = 9
BRANCH_KINDS = ("Windmill", "Watermill", "Isolated Monastery", "Farmstead")
SIDE = 600
CELL = 1.0
HALF_MAP = SIDE * CELL / 2.0
M_PER_UNIT = 500.0          # S1: one world map unit
V_SCALE = 5.0               # metres per world-raster height unit
BLEND_IN, BLEND_OUT = 200.0, 290.0
ROAD_W = {"kings": 6.0, "local": 4.0, "track": 2.6}
PATH_W = 1.4
GRID = 4.0                  # the router's cell (metres)
HIDDEN_ROAD_REACH = 2.0     # map units (~1 km: covers HALF_MAP + 150 m local window and 1.5-unit bearing reach)

FORMS = {
    "Coastline": ("headland", "bay", "shingle_spit", "salt_marsh"),
    "Beach": ("dunes", "strand_bluff", "stream_mouth"),
    "Riverbank": ("meander", "gorge", "braided"),
    "Wetlands": ("fen", "carr", "mere"),
    "Plains": ("open", "dene", "ridge"),
    "Scrubland": ("heath", "gorse_hill", "broken"),
    "Forest": ("glade", "ravine", "old_wood"),
    "Hills": ("rolling", "crest", "valley"),
}
ROCK_KINDS = ("talus", "outcrop", "tor", "stack", "shelf", "crag", "spoil")

# ---------------------------------------------------------------------------
# THE BIOME TABLE. relief: (lo, hi) metres of natural relief within 250 m of the centre; tilt: (lo, hi) the
# regional fall in m/m; octaves: (wavelength m, weight, ridged).
# ---------------------------------------------------------------------------
TERRAIN = {
    "Plains": {"relief": (2.5, 6.0), "tilt": (0.0, 0.010),
               "oct": ((420, 1.0, 0), (210, 0.5, 0), (90, 0.2, 0), (30, 0.06, 0))},
    "Scrubland": {"relief": (5.0, 12.0), "tilt": (0.0, 0.020),
                  "oct": ((300, 1.0, 0), (150, 0.55, 0), (70, 0.3, 0), (25, 0.12, 0))},
    "Forest": {"relief": (6.0, 16.0), "tilt": (0.0, 0.020),
               "oct": ((320, 1.0, 0), (160, 0.6, 0), (80, 0.3, 0), (35, 0.12, 0), (14, 0.04, 0))},
    "Hills": {"relief": (22.0, 45.0), "tilt": (0.010, 0.045),
              "oct": ((360, 1.0, 1), (180, 0.6, 1), (90, 0.3, 0), (40, 0.12, 0), (16, 0.05, 0))},
    "Foothills": {"relief": (15.0, 35.0), "tilt": (0.015, 0.045),
                  "oct": ((320, 1.0, 1), (160, 0.55, 0), (80, 0.25, 0), (35, 0.10, 0), (14, 0.04, 0))},
    "Mountainside": {"relief": (60.0, 140.0), "tilt": (0.100, 0.220),
                     "oct": ((260, 1.0, 1), (130, 0.7, 1), (60, 0.4, 1), (25, 0.18, 0), (10, 0.06, 0))},
    "Highland Pass": {"relief": (50.0, 110.0), "tilt": (0.020, 0.060),
                      "oct": ((300, 1.0, 1), (140, 0.6, 1), (60, 0.3, 0), (24, 0.12, 0))},
    "Riverbank": {"relief": (3.0, 8.0), "tilt": (0.004, 0.012),
                  "oct": ((400, 1.0, 0), (200, 0.5, 0), (80, 0.2, 0), (25, 0.06, 0))},
    "Wetlands": {"relief": (1.0, 2.5), "tilt": (0.0, 0.002),
                 "oct": ((300, 1.0, 0), (120, 0.6, 0), (40, 0.4, 0), (12, 0.3, 0))},
    "Coastline": {"relief": (6.0, 14.0), "tilt": (0.004, 0.025),
                  "oct": ((320, 1.0, 0), (160, 0.55, 0), (70, 0.3, 0), (25, 0.12, 0))},
    "Beach": {"relief": (3.0, 6.0), "tilt": (0.002, 0.010),
              "oct": ((360, 1.0, 0), (180, 0.5, 0), (60, 0.2, 0))},
    "Cliffs": {"relief": (6.0, 14.0), "tilt": (0.004, 0.020),
               "oct": ((340, 1.0, 0), (170, 0.5, 0), (70, 0.25, 0), (25, 0.1, 0))},
}
COAST_BIOMES = ("Coastline", "Beach", "Cliffs")
HIGH = ("Foothills", "Mountainside", "Highland Pass")
LOWLAND = ("Plains", "Scrubland", "Forest", "Hills")

# Where the water's edge stands from the centre (metres): by the coast's kind, and by a few landmark kinds that
# stand AT the water (a lighthouse on the cliff top, a shack on the shore).
COAST_BAND = {"cliff": (45.0, 140.0), "beach": (55.0, 150.0), "shore": (40.0, 120.0), "lake": (40.0, 120.0)}
KIND_COAST = {"Lighthouse": (30.0, 55.0), "Fishing Shack": (7.5, 9.5), "Pearl Diver's Camp": (26.0, 50.0),
              "Shipwreck": (30.0, 60.0), "Smuggler's Cove": (30.0, 55.0), "Salt Pans": (40.0, 80.0)}
LOW_COAST_KINDS = ("Shipwreck", "Salt Pans", "Pearl Diver's Camp")
WATER_DOOR_KINDS = ("Ferry Crossing", "Fishing Shack", "Swamp Witch's Hut", "Smuggler's Cove")

SPECIES = {
    "Forest": (("oak", 0.42), ("lime", 0.2), ("birch", 0.26), ("pine", 0.08), ("dead", 0.04)),
    "Plains": (("oak", 0.45), ("bush", 0.4), ("lime", 0.1), ("birch", 0.05)),
    "Scrubland": (("bush", 0.5), ("birch", 0.22), ("dead", 0.18), ("pine", 0.1)),
    "Hills": (("birch", 0.38), ("pine", 0.28), ("bush", 0.28), ("dead", 0.06)),
    # the high ground is spruce and fir country: the renderer's "pine" is a broad umbrella crown, wrong on a
    # mountain (bench S2), and dead snags read as clutter in numbers
    "Foothills": (("spruce", 0.4), ("birch", 0.34), ("fir", 0.2), ("dead", 0.06)),
    "Mountainside": (("spruce", 0.5), ("fir", 0.46), ("dead", 0.04)),
    "Highland Pass": (("fir", 0.5), ("spruce", 0.42), ("dead", 0.08)),
    "Riverbank": (("birch", 0.35), ("oak", 0.3), ("bush", 0.3), ("lime", 0.05)),
    "Wetlands": (("birch", 0.35), ("bush", 0.3), ("dead", 0.35)),
    "Coastline": (("bush", 0.55), ("pine", 0.2), ("dead", 0.25)),
    "Beach": (("bush", 0.7), ("pine", 0.2), ("dead", 0.1)),
    "Cliffs": (("bush", 0.6), ("dead", 0.22), ("pine", 0.18)),
}
HIGH_SPECIES = (("pine", 0.45), ("spruce", 0.3), ("fir", 0.25))
# Places where the dead stand among the living: moor, fen, ruin and battlefield.
DEAD_KINDS = ("Overgrown Ruins", "Ancient Battlefield", "Peat Bog", "Swamp Witch's Hut", "Griffon's Peak",
              "Watchtower Ruin", "Bandit Hideout")
ROCKINESS = {"Mountainside": 0.3, "Highland Pass": 0.28, "Foothills": 0.14, "Hills": 0.1, "Cliffs": 0.1,
             "Coastline": 0.08, "Scrubland": 0.04, "Beach": 0.02, "Forest": 0.02, "Plains": 0.01,
             "Riverbank": 0.02, "Wetlands": 0.01}
ROCK_CAP = 260
COVER = {
    "Forest": {"grass": 0.35, "bracken": 0.75, "heather": 0.05, "marram": 0.0, "reed": 0.0},
    "Plains": {"grass": 0.95, "bracken": 0.05, "heather": 0.0, "marram": 0.0, "reed": 0.0},
    "Scrubland": {"grass": 0.45, "bracken": 0.35, "heather": 0.8, "marram": 0.0, "reed": 0.0},
    "Hills": {"grass": 0.8, "bracken": 0.35, "heather": 0.4, "marram": 0.0, "reed": 0.0},
    "Foothills": {"grass": 0.6, "bracken": 0.3, "heather": 0.55, "marram": 0.0, "reed": 0.0},
    "Mountainside": {"grass": 0.35, "bracken": 0.05, "heather": 0.35, "marram": 0.0, "reed": 0.0},
    "Highland Pass": {"grass": 0.4, "bracken": 0.05, "heather": 0.5, "marram": 0.0, "reed": 0.0},
    "Riverbank": {"grass": 0.85, "bracken": 0.15, "heather": 0.0, "marram": 0.0, "reed": 0.6},
    "Wetlands": {"grass": 0.5, "bracken": 0.05, "heather": 0.2, "marram": 0.0, "reed": 0.9},
    "Coastline": {"grass": 0.65, "bracken": 0.1, "heather": 0.5, "marram": 0.25, "reed": 0.0},
    "Beach": {"grass": 0.25, "bracken": 0.0, "heather": 0.05, "marram": 0.85, "reed": 0.0},
    "Cliffs": {"grass": 0.7, "bracken": 0.1, "heather": 0.5, "marram": 0.1, "reed": 0.0},
}
SILHOUETTE_TYPES = {"Fortification": "castle", "Settlement": "town", "Village": "village", "Mountain": "mountains"}
SILHOUETTE_REACH = 80.0     # map units (40 km)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _seed(key):
    return zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF


def _rng(key):
    return np.random.default_rng(_seed(key))


def _smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _dir(bearing):
    """The unit vector (east, south) toward a compass bearing (0 = north = -z, clockwise)."""
    b = math.radians(bearing)
    return math.sin(b), -math.cos(b)


def _bearing(dx, dz):
    return math.degrees(math.atan2(dx, -dz)) % 360.0


def _grid():
    ax = np.arange(SIDE, dtype=np.float64) * CELL - HALF_MAP
    U, V = np.meshgrid(ax, ax)          # U[i, j] = east offset of column j; V[i, j] = south offset of row i
    return U, V


def _noise2(key, wavelength):
    """Smooth value noise in about [-1, 1] over the grid, one octave (cubic spline over a keyed lattice)."""
    from scipy.ndimage import map_coordinates
    rng = _rng(f"{key}|n2|{wavelength}")
    m = int(SIDE * CELL / wavelength) + 6
    lat = rng.random((m, m)) * 2.0 - 1.0
    off = rng.random(2) + 1.0
    idx = np.arange(SIDE, dtype=np.float64) * CELL / wavelength
    I, J = np.meshgrid(idx + off[0], idx + off[1], indexing="ij")
    return map_coordinates(lat, [I, J], order=3, mode="nearest")


def _noise1(key, wavelength, t):
    """Smooth 1-D value noise in about [-1, 1] at positions t (metres)."""
    from scipy.ndimage import map_coordinates
    rng = _rng(f"{key}|n1|{wavelength}")
    t = np.asarray(t, dtype=np.float64)
    lo = -1000.0
    # the lattice runs from `lo` as far as `t` needs; its values are drawn in order, so a longer
    # lattice keeps every value a shorter one had (the same t always meets the same noise)
    span = max(2000.0, float(t.max()) - lo if t.size else 2000.0)
    m = int(span / wavelength) + 8
    lat = rng.random(m) * 2.0 - 1.0
    c = (t - lo) / wavelength + 2.0
    return map_coordinates(lat, [c], order=3, mode="nearest")


def _sample(h, u, v):
    """Bilinear height at local offsets (u, v) from the centre (arrays or scalars)."""
    from scipy.ndimage import map_coordinates
    u = np.atleast_1d(np.asarray(u, dtype=np.float64))
    v = np.atleast_1d(np.asarray(v, dtype=np.float64))
    return map_coordinates(h, [(v + HALF_MAP) / CELL, (u + HALF_MAP) / CELL], order=1, mode="nearest")


def _densify(pts, step):
    out = []
    for (x0, z0), (x1, z1) in zip(pts[:-1], pts[1:]):
        n = max(1, int(math.ceil(math.hypot(x1 - x0, z1 - z0) / step)))
        for k in range(n):
            f = k / n
            out.append((x0 + (x1 - x0) * f, z0 + (z1 - z0) * f))
    out.append(tuple(pts[-1]))
    return out


def _chaikin(pts, rounds=2):
    for _r in range(rounds):
        if len(pts) < 3:
            return pts
        out = [pts[0]]
        for (x0, z0), (x1, z1) in zip(pts[:-1], pts[1:]):
            out.append((0.75 * x0 + 0.25 * x1, 0.75 * z0 + 0.25 * z1))
            out.append((0.25 * x0 + 0.75 * x1, 0.25 * z0 + 0.75 * z1))
        out.append(pts[-1])
        pts = out
    return pts


def _length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts[:-1], pts[1:]))


def _clip_lines(pts, lim=HALF_MAP - 0.5):
    """The pieces of a polyline inside the map square, [[(u, v), ...], ...] (shapely)."""
    from shapely.geometry import LineString, box
    if len(pts) < 2:
        return []
    g = LineString(pts).intersection(box(-lim, -lim, lim, lim))
    parts = []
    geoms = getattr(g, "geoms", [g])
    for p in geoms:
        if p.is_empty or p.geom_type != "LineString":
            continue
        parts.append([(float(x), float(z)) for x, z in p.coords])
    return parts


def _simplify(pts, tol=0.4):
    from shapely.geometry import LineString
    if len(pts) < 3:
        return pts
    return [(float(x), float(z)) for x, z in LineString(pts).simplify(tol).coords]


# ---------------------------------------------------------------------------
# Paths on disk
# ---------------------------------------------------------------------------
def heightmap_path(host_id):
    from db import world_paths
    return os.path.join(world_paths.tier3_dir(), f"{host_id}_wild.bin")


def layout_path(host_id):
    from db import world_paths
    return os.path.join(world_paths.tier3_dir(), f"{host_id}_wild.json")


def heightmap_url(host_id):
    return f"/api/world/terrain/wild/{host_id}/heightmap"


# ---------------------------------------------------------------------------
# The world raster (optional: an old world's slope and the far ring's offset). Absent under the probes.
# ---------------------------------------------------------------------------
_RASTER = {}


def _raster():
    from db import world_paths
    d = world_paths.assets_dir()
    hp, cp = os.path.join(d, "heightmap.bin"), os.path.join(d, "colormap.png")
    if not (os.path.exists(hp) and os.path.exists(cp)):
        return None
    key = (hp, os.path.getmtime(hp))
    hit = _RASTER.get("v")
    if hit is not None and hit[0] == key:
        return hit[1]
    try:
        from PIL import Image
        with Image.open(cp) as img:
            w, h = img.size
        arr = np.fromfile(hp, dtype=np.float32)
        if arr.size != w * h:
            return None
        arr = arr.reshape(h, w)
    except Exception as exc:
        print(f"[wild_map] no world raster: {exc}")
        return None
    _RASTER["v"] = (key, arr)
    return arr


def _raster_at(arr, x, y):
    if arr is None or x is None or y is None:
        return None
    h, w = arr.shape
    x = min(max(float(x), 0.0), w - 1.001)
    y = min(max(float(y), 0.0), h - 1.001)
    i, j = int(y), int(x)
    fy, fx = y - i, x - j
    a = arr[i, j] * (1 - fx) + arr[i, j + 1] * fx
    b = arr[i + 1, j] * (1 - fx) + arr[i + 1, j + 1] * fx
    return float(a * (1 - fy) + b * fy)


def _raster_slope(arr, x, y):
    """(slope in raster units per map unit, the compass bearing the ground falls toward) or None."""
    if arr is None:
        return None
    hx0, hx1 = _raster_at(arr, x - 2.0, y), _raster_at(arr, x + 2.0, y)
    hy0, hy1 = _raster_at(arr, x, y - 2.0), _raster_at(arr, x, y + 2.0)
    gx, gy = (hx1 - hx0) / 4.0, (hy1 - hy0) / 4.0
    g = math.hypot(gx, gy)
    if g < 1e-6:
        return 0.0, None
    return g, _bearing(-gx, -gy)


# ---------------------------------------------------------------------------
# The roads of the world (every HAS_ROAD polyline, once per process; reverse duplicates dropped, S5)
# ---------------------------------------------------------------------------
_ROADS = {}
_LAST_CONN = {}
_LOCK = threading.RLock()


def reset_caches():
    _ROADS.clear()
    _RASTER.clear()
    _LAST_CONN.clear()


def _remember_conn(conn):
    if conn is None:
        return
    try:
        from db import world_paths
        _LAST_CONN["ref"] = weakref.ref(conn)
        _LAST_CONN["dir"] = world_paths.tier3_dir()
    except (TypeError, Exception):
        pass


def _live_conn():
    try:
        import world_manager
        if callable(world_manager.get_handles):
            c = world_manager.get_handles()[1]
            if c is not None:
                return c
    except Exception:
        pass
    wapi = sys.modules.get("world_api")
    if wapi is not None:
        c = getattr(wapi, "_conn", None)
        if c is not None:
            return c
    ref = _LAST_CONN.get("ref")
    c = ref() if callable(ref) else None
    if c is not None:
        try:
            from db import world_paths
            if _LAST_CONN.get("dir") != world_paths.tier3_dir():
                return None
            c.execute("RETURN 1")
            return c
        except Exception:
            _LAST_CONN.clear()
    return None


def _all_roads(conn, hidden=None):
    _remember_conn(conn)
    if hidden is None:
        from db import sites
        hidden = sites.hidden_ids(conn)
    else:
        hidden = frozenset(hidden)
    all_roads = _ROADS.get("v")
    if (all_roads is None or _ROADS.get("conn") != id(conn)
            or bool(hidden - _ROADS.get("hidden_snap", frozenset()))):
        out, seen = [], set()
        for a, b, cost, raw in _rows(conn, "MATCH (a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode) "
                                           "RETURN a.id, b.id, e.travel_cost, e.path ORDER BY a.id, b.id"):
            a_s, b_s = str(a), str(b)
            key = (a_s, b_s) if a_s < b_s else (b_s, a_s)
            if key in seen:
                continue
            try:
                pts = json.loads(raw) if raw else []
            except (TypeError, ValueError):
                pts = []
            pts = [(float(p[0]), float(p[1])) for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(pts) < 2:
                continue
            seen.add(key)
            out.append((a_s, b_s, int(cost or 2), pts))
        _ROADS.update({"v": out, "conn": id(conn), "hidden_snap": hidden})
        all_roads = out
    return all_roads, hidden


def world_roads(conn, hidden=None):
    """[(a, b, cost, [(x, y), ...])] of every road, each once: the DIRECTED edges read as stored, and an edge
    whose reverse was already read (the network stores both ways) dropped."""
    all_roads, hidden = _all_roads(conn, hidden=hidden)
    if not hidden:
        return all_roads
    return [r for r in all_roads if r[0] not in hidden and r[1] not in hidden]


def nearest_road(conn, wx, wy, hidden=None):
    """(distance in map units, (x, y) the nearest point on any road, the road) from a world point, or None."""
    best = None
    for road in world_roads(conn, hidden=hidden):
        pts = road[3]
        for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
            dx, dy = x1 - x0, y1 - y0
            ll = dx * dx + dy * dy
            t = 0.0 if ll < 1e-12 else max(0.0, min(1.0, ((wx - x0) * dx + (wy - y0) * dy) / ll))
            qx, qy = x0 + dx * t, y0 + dy * t
            d = math.hypot(wx - qx, wy - qy)
            if best is None or d < best[0]:
                best = (d, (qx, qy), road)
    return best


def road_bearings_near(conn, wx, wy, reach=1.0, hidden=None):
    """The compass bearings from a world point to every stretch of road within `reach` map units of it (each
    segment sampled every 0.1 unit; the point itself and its first 40 m left out)."""
    out = []
    for _a, _b, _c, pts in world_roads(conn, hidden=hidden):
        for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
            if min(x0, x1) > wx + reach or max(x0, x1) < wx - reach or min(y0, y1) > wy + reach \
                    or max(y0, y1) < wy - reach:
                continue
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.1))
            for k in range(n + 1):
                x, y = x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n
                d = math.hypot(x - wx, y - wy)
                if 0.08 < d <= reach:
                    out.append(_bearing(x - wx, y - wy))
    return out


def free_bearing(taken, prefer):
    """The bearing (5 degree steps) farthest from every bearing in `taken`, the nearest to `prefer` among
    the best: an old world's sea goes where no road runs."""
    if not taken:
        return prefer
    best = None
    for k in range(72):
        b = k * 5.0
        gap = min(abs((b - t + 180.0) % 360.0 - 180.0) for t in taken)
        off = abs((b - prefer + 180.0) % 360.0 - 180.0)
        if best is None or gap > best[0] + 1e-9 or (abs(gap - best[0]) <= 1e-9 and off < best[1]):
            best = (gap, off, b)
    return best[2]


def raster_water(arr, x, y, reach=8.0):
    """(bearing, distance in map units) from a world point to the nearest water of the world raster (height
    <= 0), ring by ring, or None (no raster, no water within `reach`)."""
    if arr is None:
        return None
    r = 0.25
    while r <= reach:
        hits = []
        for k in range(48):
            b = k * 7.5
            dx, dy = _dir(b)
            v = _raster_at(arr, x + dx * r, y + dy * r)
            if v is not None and v <= 0.0:
                hits.append(b)
        if hits:
            sx = sum(math.sin(math.radians(b)) for b in hits)
            sy = sum(math.cos(math.radians(b)) for b in hits)
            return (math.degrees(math.atan2(sx, sy)) % 360.0, r)
        r += 0.25
    return None


def _water_bearing_for_struct(conn, sid, sname, sblob, sx, sy, hidden=None):
    from db import open_country as oc
    parent = oc._biome_parent(conn, sid)
    if parent is None:
        return None
    biome = parent["type"]
    kind = oc.kind_of(sblob, sname) or sblob.get("kind") or biome
    setting = parent["blob"].get("setting") if isinstance(parent["blob"].get("setting"), dict) else {}
    prow = _one(conn, "MATCH (p:LocationNode {id: $id}) RETURN p.x, p.y", {"id": parent["id"]})
    px, py = (float(prow[0] or 0.0), float(prow[1] or 0.0)) if prow else (sx, sy)
    fresh_meta = oc.scene_meta(biome, parent["id"], parent["blob"], kind)
    meta = {**fresh_meta, **(sblob["scene"] if isinstance(sblob.get("scene"), dict) else {})}
    wf = oc.water_facts(biome, parent["id"], setting, kind, (sx - px, sy - py))
    wb = meta.get("water_bearing") if meta.get("water_bearing") is not None else wf["water_bearing"]
    coast_set = setting.get("coast") if isinstance(setting.get("coast"), dict) else None
    if biome in ("Coastline", "Beach", "Cliffs") and not coast_set and wb is not None:
        rw = raster_water(_raster(), sx, sy)
        if rw is not None:
            wb = round(rw[0], 1)
        else:
            wb = free_bearing(road_bearings_near(conn, sx, sy, hidden=hidden), float(wb))
    if wb is None:
        wb = _unit(f"{sid}|wb") * 360.0
    return round(float(wb) % 360.0, 1)


def road_bearing(conn, wx, wy, hidden=None):
    """The compass bearing from a world point to the nearest road, or None (no road in the world). The door of
    a landmark built for the first time is turned to it (open_country.ensure_landmark_host) -- except the four
    built water landmarks, whose door turns to the water instead."""
    from db import open_country as oc
    if hidden is None:
        from db import sites
        hidden = sites.hidden_ids(conn)
    else:
        hidden = frozenset(hidden)
    for sid, sname, sx, sy, sraw in _rows(
            conn, "MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name, s.x, s.y, s.blob "
                  "ORDER BY s.id"):
        if str(sid) in hidden:
            continue
        if sx is None or sy is None or math.hypot(float(sx) - wx, float(sy) - wy) > 1e-3:
            continue
        sblob = oc._blob(sraw)
        if bool(sblob.get("point_scene")):
            continue
        kind = oc.kind_of(sblob, sname) or sblob.get("kind")
        if kind in WATER_DOOR_KINDS:
            wb = _water_bearing_for_struct(conn, sid, sname, sblob, float(sx), float(sy), hidden=hidden)
            if wb is not None:
                return wb
    hit = nearest_road(conn, wx, wy, hidden=hidden)
    if hit is None or hit[0] < 1e-9:
        return None
    qx, qy = hit[1]
    return round(_bearing(qx - wx, qy - wy), 1)


def mill_bank_turn(conn, sid, hidden=None):
    """{"angle", "bank"} for an UNMINTED watermill that stands by a river, else None: `bank` is the compass bearing
    of the river from the mill (the scene's own water bearing, the one facts() lays the river on), `angle` the lot's
    angle that turns the plan's stream side (+x, or -x mirrored) to it -- bank - 90 unmirrored, bank + 90 mirrored,
    exactly what landmark_plans._stream_mirror then picks -- so the wheel's plane (the plan's y axis) runs ALONG the
    current. Of the two, the one whose door (the plan's -y face) looks the more nearly toward the nearest road, so
    the track still reaches it: the door then faces up- or downstream along the bank (user, 2026-11-01).
    Called by open_country.ensure_landmark_host before the mint; a mill with rooms is never turned."""
    from db import open_country as oc
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.x, s.y, s.blob", {"id": sid})
    if row is None:
        return None
    sname, sx, sy, sraw = row
    sblob = oc._blob(sraw)
    if sblob.get("point_scene") or oc.kind_of(sblob, sname) != "Watermill" or sx is None or sy is None:
        return None
    parent = oc._biome_parent(conn, sid)
    if parent is None or parent["type"] != "Riverbank":
        return None
    setting = parent["blob"].get("setting") if isinstance(parent["blob"].get("setting"), dict) else {}
    prow = _one(conn, "MATCH (p:LocationNode {id: $id}) RETURN p.x, p.y", {"id": parent["id"]})
    px, py = (float(prow[0] or 0.0), float(prow[1] or 0.0)) if prow else (float(sx), float(sy))
    fresh_meta = oc.scene_meta(parent["type"], parent["id"], parent["blob"], "Watermill")
    meta = {**fresh_meta, **(sblob["scene"] if isinstance(sblob.get("scene"), dict) else {})}
    wf = oc.water_facts(parent["type"], parent["id"], setting, "Watermill", (float(sx) - px, float(sy) - py))
    water = meta.get("water") or wf["water"]
    wb = meta.get("water_bearing") if meta.get("water_bearing") is not None else wf["water_bearing"]
    if water != "river" or wb is None:
        return None
    bank = round(float(wb) % 360.0, 1)
    cands = [round((bank - 90.0) % 360.0, 1), round((bank + 90.0) % 360.0, 1)]
    hit = nearest_road(conn, float(sx), float(sy), hidden=hidden)
    if hit is not None and hit[0] > 1e-9:
        qx, qy = hit[1]
        rb = _bearing(qx - float(sx), qy - float(sy))
        pick = min(cands, key=lambda a: (abs((a - rb + 180.0) % 360.0 - 180.0), a))
    else:
        pick = cands[0] if _unit(f"{sid}|bankside") < 0.5 else cands[1]
    return {"angle": pick, "bank": bank}


# ---------------------------------------------------------------------------
# THE FACTS of a host
# ---------------------------------------------------------------------------
def _band(lo_hi, t):
    lo, hi = lo_hi
    return lo + (hi - lo) * max(0.0, min(1.0, t))


def _pick_form(biome, point_id, kind, river_set=None, child_kinds=(), water=None, hilltop=False):
    """The landform variant for a biome point: forced by the point's own facts first, else a crc32 hash of
    the point id. Biomes outside FORMS get None (except old-world Cliffs hosting a low-coast site kind)."""
    if biome == "Cliffs":
        if kind == "Salt Pans":
            return "salt_marsh"
        if kind in ("Shipwreck", "Pearl Diver's Camp"):
            return "bay"
        return None
    if biome not in FORMS:
        return None
    kinds = (kind,) + tuple(child_kinds)
    if biome == "Coastline":
        if any(k in ("Lighthouse", "Smuggler's Cove") for k in kinds):
            return "headland"
        if any(k == "Salt Pans" for k in kinds):
            return "salt_marsh"
        if any(k == "Shipwreck" for k in kinds) or kind == "Pearl Diver's Camp":
            return "bay"
        if kind == "Fishing Shack":
            return "headland" if (_seed(f"{point_id}|form") % 2 == 0) else "salt_marsh"
    elif biome == "Beach":
        if any(k in ("Shipwreck", "Fishing Shack") for k in kinds):
            return "dunes"
    elif biome == "Riverbank":
        if kind in ("Ferry Crossing", "Fishing Shack"):
            return "meander"
        if river_set and float(river_set.get("width") or 0.0) >= 2.0:
            return "braided"
    elif biome == "Plains":
        if water == "river":
            return "dene"
    elif biome == "Hills":
        if hilltop and (_seed(f"{point_id}|form|crest") % 2 == 0):
            return "crest"
    opts = FORMS[biome]
    form = opts[_seed(f"{point_id}|form") % len(opts)]
    if form == "braided" and biome == "Riverbank" and river_set and int(river_set.get("rule") or 0) >= 2:
        # (review) a river-rule river braids only where it is wide enough: its braid is one 40 m+ channel, and over a
        # fordable stream that would turn db/crossings' ford into a bridge. A narrow one is a single meander.
        from db.settlement_setting import river_width_m
        if river_width_m(river_set.get("width") or 0.0, river_set["rule"]) < 25.0:
            return "meander"
    return form


def _site_of(kind):
    """{kind, pad_r, clear_r} for a 'scene'-mode landmark kind from its dressing in
    open_country.KINDS (R = largest outer ring radius or near= d distance + 2.0 m), else None."""
    from db import open_country as oc
    if oc.mode_of(kind) != "scene":
        return None
    outer = 0.0
    for item in (oc.KINDS.get(kind) or {}).get("dressing") or ():
        ring = item.get("ring")
        dist = item.get("d")
        if ring is not None:
            outer = max(outer, float(ring[1] if isinstance(ring, (tuple, list)) else ring))
        if dist is not None:
            outer = max(outer, float(dist[1] if isinstance(dist, (tuple, list)) else dist))
    if outer <= 0.0:
        outer = 15.0
    pad_r = round(outer + 2.0, 2)
    return {"kind": kind, "pad_r": pad_r, "clear_r": round(pad_r + 6.0, 2)}


def facts(conn, host_id, room=None, hidden=None):
    """Everything the map is sculpted from, for one wild host. LookupError for a node that is no wild host.
    `room` stands in for a wild room not minted yet ({id, x, y, half}: water_reach, at the mint)."""
    from db import open_country as oc
    _remember_conn(conn)
    if hidden is None:
        from db import sites
        hidden = sites.hidden_ids(conn)
    else:
        hidden = frozenset(hidden)
    hid_s = str(host_id)
    if hid_s in hidden or (hid_s.endswith("_scene") and hid_s[:-6] in hidden):
        raise LookupError(f"{host_id} is not a Structure")
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.x, s.y, s.elevation, "
                     "s.local_x, s.local_y, s.blob", {"id": host_id})
    if row is None or row[1] != "Structure":
        raise LookupError(f"{host_id} is not a Structure")
    name, _t, sx, sy, selev, slx, sly, raw = row
    blob = oc._blob(raw)
    parent = oc._biome_parent(conn, host_id)
    if parent is None or str(parent["id"]) in hidden:
        raise LookupError(f"{host_id} stands in no wilderness point")
    wild = oc.wild_room_of(conn, host_id) or room
    if wild is None and oc.kind_of(blob, name) in BRANCH_KINDS:
        wild = oc.wild_room_of(conn, oc.point_scene_id(parent["id"])) or {
            "id": None,
            "x": float(slx if slx is not None else oc.CENTRE),
            "y": float(sly if sly is not None else oc.CENTRE),
            "half": oc.HALF,
        }
    if wild is None:
        raise LookupError(f"{host_id} has no wild room")
    biome = parent["type"]
    point_scene = bool(blob.get("point_scene"))
    kind = (oc.kind_of(blob, None) or biome) if point_scene else (oc.kind_of(blob, name) or oc._stamped_kind(blob) or blob.get("kind") or biome)
    fresh_meta = oc.scene_meta(biome, parent["id"], parent["blob"], kind)
    meta = {**fresh_meta, **(blob["scene"] if isinstance(blob.get("scene"), dict) else {})}
    if fresh_meta.get("water") is not None and meta.get("water") is None:
        meta["water"] = fresh_meta["water"]
        meta["water_bearing"] = fresh_meta["water_bearing"]
    setting = parent["blob"].get("setting") if isinstance(parent["blob"].get("setting"), dict) else {}
    prow = _one(conn, "MATCH (p:LocationNode {id: $id}) RETURN p.x, p.y, p.elevation", {"id": parent["id"]})
    px, py, pelev = (float(prow[0] or 0.0), float(prow[1] or 0.0), float(prow[2] or 0.0)) if prow else (0, 0, 0)
    sx, sy = float(sx if sx is not None else px), float(sy if sy is not None else py)
    key = host_id
    f = {"host": host_id, "name": name, "biome": biome, "kind": kind, "point": parent["id"],
         "point_scene": point_scene, "meta": meta, "key": key,
         "center": (float(wild["x"]), float(wild["y"])), "heart": float(wild["half"]),
         "wild_room": wild["id"],
         "world": (sx, sy), "anchor": (float(slx if slx is not None else 50.0), float(sly if sly is not None else 50.0)),
         "offset": (sx - px, sy - py),
         "_hidden": hidden}  # PRIVATE: threading only; facts never leave this module - never serialise it
    spec = TERRAIN[biome]

    # ---- elevation (raster units) and the far raster ------------------------------------------------------
    arr = _raster()
    relief_set = setting.get("relief") if isinstance(setting.get("relief"), dict) else {}
    elev_r = relief_set.get("elevation")
    rast = _raster_at(arr, sx, sy)
    if elev_r is None:
        elev_r = rast if rast is not None else 15.0 * float(selev if selev is not None else pelev)
    f["elev_r"] = float(elev_r)
    f["raster_elev"] = rast

    # ---- relief: the band, the fall, a crown --------------------------------------------------------------
    rel8 = relief_set.get("relief8")
    t_rel = _unit(f"{key}|relief")
    if rel8 is not None:
        t_rel = 0.35 * t_rel + 0.65 * max(0.0, min(1.0, float(rel8) / 6.0))
    f["amp"] = _band(spec["relief"], t_rel)
    slope = relief_set.get("slope")
    aspect = relief_set.get("aspect_deg")
    if slope is None:
        rs = _raster_slope(arr, sx, sy)
        if rs is not None:
            slope, aspect = rs if aspect is None else (rs[0], aspect)
    lo, hi = spec["tilt"]
    if slope is not None:
        g = min(hi, max(lo, float(slope) * V_SCALE / M_PER_UNIT * 4.0))
    else:
        g = _band((lo, hi), _unit(f"{key}|tilt"))
    if aspect is None:
        aspect = _unit(f"{key}|aspect") * 360.0
    f["hilltop"] = bool(relief_set.get("hilltop")) if relief_set else (
        biome in ("Hills", "Foothills", "Mountainside") and _unit(f"{key}|crown") < 0.4)

    # ---- the water ---------------------------------------------------------------------------------------
    wf = oc.water_facts(biome, parent["id"], setting, kind, f["offset"])
    water = meta.get("water") or wf["water"]
    wb = meta.get("water_bearing") if meta.get("water_bearing") is not None else wf["water_bearing"]
    if not point_scene and kind in WATER_DOOR_KINDS:
        if blob.get("angle") is not None:
            wb = float(blob["angle"]) % 360.0
        elif wb is None:
            wb = round(_unit(f"{key}|wb") * 360.0, 1)
    if water is not None and meta.get("water") is None:
        meta["water"] = water
        meta["water_bearing"] = wb
    coast_set = setting.get("coast") if isinstance(setting.get("coast"), dict) else None
    river_set = setting.get("river") if isinstance(setting.get("river"), dict) else None
    ox, oy = f["offset"]

    child_kinds = []
    if biome in FORMS and point_scene:
        for _sid, sname, sblob in _rows(
                conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                      "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id", {"p": parent["id"]}):
            if str(_sid) in hidden:
                continue
            ck = oc.kind_of(oc._blob(sblob), sname)
            if ck:
                child_kinds.append(ck)
    f["form"] = _pick_form(biome, parent["id"], kind, river_set=river_set, child_kinds=child_kinds,
                           water=water, hilltop=f["hilltop"])

    def toward(bearing):
        """How far the host stands ALONG a bearing from its point, in metres."""
        dx, dz = _dir(bearing)
        return (ox * dx + oy * dz) * M_PER_UNIT

    f["coast"] = None
    if biome in ("Coastline", "Beach", "Cliffs") and water in ("sea", "lake") and wb is not None:
        if (biome == "Cliffs" and kind not in LOW_COAST_KINDS and kind != "Fishing Shack") or kind == "Smuggler's Cove":
            ckind = "cliff"
        elif kind in LOW_COAST_KINDS:
            ckind = "beach" if biome == "Beach" else "shore"
        elif biome == "Beach":
            ckind = "beach"
        else:
            ckind = (coast_set or {}).get("kind") or "shore"
            if kind == "Fishing Shack" and ckind == "cliff":
                ckind = "shore"
            ckind = {"cliff": "cliff", "beach": "beach"}.get(ckind, "shore")
        if water == "lake" and kind != "Smuggler's Cove":
            ckind = "lake"
        band = KIND_COAST.get(kind) or COAST_BAND[ckind]
        rw = None
        if not coast_set and not (not point_scene and kind in WATER_DOOR_KINDS and blob.get("angle") is not None):
            # AN OLD WORLD stores no coast: its sea is where the world raster has water, else (no
            # raster: the probes) on the side no road runs to -- never a crc32 bearing a road runs into
            rw = raster_water(arr, sx, sy)
            if rw is not None:
                wb = round(rw[0], 1)
            else:
                wb = free_bearing(road_bearings_near(conn, sx, sy, hidden=hidden), float(wb))
        if coast_set and coast_set.get("dist") is not None:
            d = float(coast_set["dist"]) * M_PER_UNIT - toward(wb)
            d = min(band[1], max(band[0], d))
        elif rw is not None:
            d = min(band[1], max(band[0], rw[1] * M_PER_UNIT - 60.0))
        else:
            d = _band(band, _unit(f"{key}|coast"))
        f["coast"] = {"kind": ckind, "bearing": float(wb), "dist": d}
        if aspect is None or not relief_set.get("aspect_deg"):
            aspect = float(wb)          # the land falls to the sea
    elif wf["inland_coast"] is not None:
        ic = wf["inland_coast"]
        ck_in = "cliff" if kind == "Smuggler's Cove" else ic["kind"]
        d_in = _band(KIND_COAST["Fishing Shack"], _unit(f"{key}|coast")) if kind == "Fishing Shack" else float(ic["dist"])
        f["coast"] = {"kind": ck_in, "bearing": float(wb if wb is not None else ic["bearing"]), "dist": d_in}
    elif not point_scene and kind == "Smuggler's Cove":
        f["coast"] = {"kind": "cliff", "bearing": float(wb), "dist": 35.0}
    f["river"] = None
    f["beck"] = None
    if ((biome == "Foothills" or (biome == "Plains" and f["form"] == "dene"))
            and water == "river" and (point_scene or kind not in ("Ferry Crossing", "Fishing Shack"))):
        b_brg = float(wb) if wb is not None else (_unit(f"{key}|beck|b") * 360.0)
        if river_set and river_set.get("dist") is not None:
            b_dist = min(56.0, max(20.0, float(river_set["dist"]) * M_PER_UNIT - toward(b_brg)))
        else:
            b_dist = _band((22.0, 48.0), _unit(f"{key}|beck|d"))
        b_w = round(_band((2.0, 4.0), _unit(f"{key}|beck|w")), 2)
        b_flow = (float(river_set["flow_bearing_deg"])
                  if river_set and river_set.get("flow_bearing_deg") is not None
                  else (b_brg + 90.0) % 360.0)
        f["beck"] = {"bearing": b_brg, "dist": b_dist, "width": b_w, "flow": b_flow}
    elif (biome == "Riverbank" and water == "river" and wb is not None) or (not point_scene and kind == "Ferry Crossing"):
        if river_set and river_set.get("dist") is not None:
            d = min(60.0, max(24.0, float(river_set["dist"]) * M_PER_UNIT - toward(wb)))
        else:
            d = _band((26.0, 55.0), _unit(f"{key}|river"))
        if f["form"] == "gorge":
            width = (min(14.0, max(8.0, 6.0 + 4.0 * float(river_set["width"])))
                     if river_set and river_set.get("width") is not None else _band((8.0, 14.0), _unit(f"{key}|rw")))
        else:
            width = (min(30.0, max(14.0, 12.0 + 6.0 * float(river_set["width"])))
                     if river_set and river_set.get("width") is not None else _band((14.0, 30.0), _unit(f"{key}|rw")))
        if river_set and river_set.get("width") is not None and int(river_set.get("rule") or 0) >= 2:
            # (PLAN_CT2 R8) a river-rule record: the town plan's curve (10..120 m), a gorge pinching it to half
            from db.settlement_setting import river_width_m
            rw2 = river_width_m(river_set["width"], river_set["rule"])
            width = round(min(24.0, max(8.0, 0.5 * rw2)), 2) if f["form"] == "gorge" else round(rw2, 2)
        if river_set and river_set.get("estate_water") and river_set.get("width_m"):
            # (PLAN_ESTATES E7fix B4) an estate mill on water no atlas river records: the estate ground's width and distance
            width = round(float(river_set["width_m"]), 2)
            d = min(60.0, max(24.0, float(river_set.get("dist_m") or 0.0) - toward(wb)))
        flow = river_set.get("flow_bearing_deg") if river_set else None
        fx_ = blob.get("crossing") if isinstance(blob.get("crossing"), dict) else {}
        if not point_scene and kind == "Ferry Crossing" and int(fx_.get("rule") or 0) >= 2 and fx_.get("width_m"):
            # (PLAN_CT2 X1) a ferry raised at a ferry site: the atlas river's own width (R8's curve) and flow there
            width = round(float(fx_["width_m"]), 2)
            d = round(width * 0.5 + 6.0, 2)
            flow = fx_.get("flow_deg") if fx_.get("flow_deg") is not None else flow
        elif not point_scene and kind == "Ferry Crossing":
            width = round(40.0 + 30.0 * _unit(f"{key}|ferry_w"), 2)
            d = round(width * 0.5 + 6.0, 2)
        elif not point_scene and kind == "Fishing Shack" and f["coast"] is None:
            width = max(width, 16.0)
            d = round(width * 0.5 + 8.0, 2)
        f["river"] = {"bearing": float(wb), "dist": d, "width": width,
                      "flow": float(flow) if flow is not None else _unit(f"{key}|flow") * 360.0}
        if not relief_set.get("aspect_deg"):
            aspect = float(wb)
    elif wf["inland_river"] is not None:
        ir = dict(wf["inland_river"])
        if river_set and river_set.get("width") is not None and int(river_set.get("rule") or 0) >= 2:
            # (R8) the river a little way off, on the same curve (open_country's 6..20 m band is the older rule)
            from db.settlement_setting import river_width_m
            ir["width"] = round(river_width_m(river_set["width"], river_set["rule"]), 2)
        if not point_scene and kind == "Fishing Shack" and f["coast"] is None:
            ir["bearing"] = float(wb if wb is not None else ir["bearing"])
            ir["width"] = max(float(ir["width"]), 16.0)
            ir["dist"] = round(ir["width"] * 0.5 + 8.0, 2)
        f["river"] = ir
    # (X1) a world forged under the crossing rule: a road meets this river as db/crossings says
    f["crossing_rule"] = max(int(setting.get("crossing_rule") or 0), int(
        (blob.get("crossing") if isinstance(blob.get("crossing"), dict) else {}).get("rule") or 0))
    if river_set and int(river_set.get("rule") or 0) >= 2:
        f["river_rule"] = int(river_set["rule"])    # (R8 follow-up) a river-rule river: its braid winds (see _terrain's braided form)
    f["fen"] = water == "fen" or biome == "Wetlands" or (not point_scene and kind == "Swamp Witch's Hut")
    f["fen_bearing"] = float(wb) if ((water == "fen" or kind == "Swamp Witch's Hut") and wb is not None) else None
    f["water_bearing"] = None if wb is None else round(float(wb), 1)
    f["tilt"] = (g, float(aspect))

    # ---- woods by octant ----------------------------------------------------------------------------------
    woods_set = setting.get("woods") if isinstance(setting.get("woods"), dict) else None
    octs = woods_set.get("by_octant") if woods_set else None
    if isinstance(octs, list) and len(octs) == 8:
        f["woods"] = [max(0.0, min(1.0, 0.5 * float(o) + 0.5 * float(meta.get("woods", 0.3)))) for o in octs]
    else:
        base = float(meta.get("woods", 0.3))
        f["woods"] = [max(0.0, min(1.0, base * (0.55 + 0.9 * _unit(f"{key}|woods|{k}")))) for k in range(8)]

    # ---- the mountains on the horizon (the setting's, else the nearest range of the county) --------------
    mts = setting.get("mountains") if isinstance(setting.get("mountains"), dict) else None
    f["mountains"] = ({"bearing": float(mts["bearing_deg"]), "dist": float(mts.get("dist") or 0.0) * M_PER_UNIT}
                      if mts and mts.get("bearing_deg") is not None else None)
    if f["mountains"] is not None:
        range_brg = float(f["mountains"]["bearing"])
    else:
        m_sil = next((s for s in _silhouettes(conn, f) if s["kind"] == "mountains"), None)
        range_brg = float(m_sil["bearing_deg"]) if m_sil is not None else ((float(aspect) + 180.0) % 360.0)
    f["range_bearing"] = round(range_brg % 360.0, 1)
    if biome in ("Foothills", "Mountainside") and f["coast"] is None and f["river"] is None:
        f["tilt"] = (g, (f["range_bearing"] + 180.0) % 360.0)
    f["local_road_pts"] = [r["pts"] for r in _local_roads(conn, f, hidden=hidden)] if biome in HIGH or biome in LOWLAND else []
    if biome == "Highland Pass":
        rb_near = road_bearings_near(conn, sx, sy, reach=1.5, hidden=hidden)
        if not rb_near and f["local_road_pts"]:
            for rpts in f["local_road_pts"]:
                if len(rpts) >= 2:
                    rb_near.append(_bearing(rpts[-1][0] - rpts[0][0], rpts[-1][1] - rpts[0][1]))
        if rb_near:
            s2 = sum(math.sin(math.radians(2.0 * b)) for b in rb_near)
            c2 = sum(math.cos(math.radians(2.0 * b)) for b in rb_near)
            f["pass_bearing"] = round((0.5 * math.degrees(math.atan2(s2, c2))) % 180.0, 1)
        else:
            f["pass_bearing"] = round((f["range_bearing"] + 90.0) % 360.0, 1)
    else:
        f["pass_bearing"] = None
    f["snow_line"] = (round(max(6.0, min(65.0, 58.0 - 2.2 * float(f["elev_r"]))), 2)
                      if biome in ("Mountainside", "Highland Pass") else None)

    # ---- the landmark (a built host or a branch structure with generated rooms) and the site --------------
    f["landmark"] = None
    f["stamped_mill"] = False
    mill_bank = None
    if not point_scene:
        if kind in BRANCH_KINDS:
            from db import landmark_plans as _lp
            if _lp.is_stamped_mill(blob, kind):
                mill_bank = blob.get("mill_bank")
                # A mill minted by the new planner (its blob carries `landmark_plan`): the exterior is drawn from
                # the plan its rooms came from. A mill WITHOUT the stamp (an old world's, minted by poi_generator)
                # stays on the branch path below: _landmark_local would fall back to a generic box over its rooms,
                # with no sails and no wheel.
                f["landmark"] = _landmark_local(conn, host_id, name, blob, kind, f)
                f["stamped_mill"] = f["landmark"] is not None
            else:
                f["landmark"] = _branch_landmark_local(conn, host_id, name, blob, kind, f)
        else:
            f["landmark"] = _landmark_local(conn, host_id, name, blob, kind, f)
    else:
        b_rows = _rows(
            conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                  "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id",
            {"p": parent["id"]},
        )
        if _STAGE_BRANCH_SID:
            b_rows = sorted(b_rows, key=lambda r: (0 if r[0] == _STAGE_BRANCH_SID else 1, r[0]))
        for b_sid, b_name, b_raw in b_rows:
            if str(b_sid) in hidden:
                continue
            b_blob = oc._blob(b_raw)
            if b_blob.get("point_scene"):
                continue
            b_kind = oc.kind_of(b_blob, b_name)
            if b_kind in BRANCH_KINDS:
                from db import landmark_plans as _lp
                stamped_b = _lp.is_stamped_mill(b_blob, b_kind)
                if stamped_b:
                    # (the stamped mill's plan frame is its OWN anchor, not the point scene's)
                    arow = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.local_x, s.local_y", {"id": b_sid})
                    f_b = dict(f, anchor=(float(arow[0] if arow and arow[0] is not None else 50.0),
                                          float(arow[1] if arow and arow[1] is not None else 50.0)))
                    lm_b = _landmark_local(conn, b_sid, b_name, b_blob, b_kind, f_b)
                else:
                    lm_b = _branch_landmark_local(conn, b_sid, b_name, b_blob, b_kind, f)
                if lm_b is not None:
                    f["landmark"] = lm_b
                    f["stamped_mill"] = bool(stamped_b)
                    mill_bank = b_blob.get("mill_bank") if stamped_b else None
                    f["kind"] = b_kind
                    kind = b_kind
                    break
    if f["landmark"] is not None and f["kind"] in BRANCH_KINDS:
        ddx_b, ddz_b = f["landmark"]["door_dir"]
        f["center"] = (
            round(f["landmark"]["door"][0] + 1.5 * ddx_b, 3),
            round(f["landmark"]["door"][1] + 1.5 * ddz_b, 3),
        )
    f["site"] = _site_of(kind) if f["landmark"] is None else None
    # A RIVERSIDE WATERMILL (user, 2026-11-01: "why not rotate the building so the wheel is in line with the
    # water?"): a mill the host step TURNED to its river (blob.mill_bank = the river's bearing, written with the angle
    # at the mint and never otherwise) gets a river laid along its wheel -- see _river, _pad, _sculpt_high_kinds. A
    # stamped mill without the key (every one minted before this) keeps its leat, as it was.
    f["bank_mill"] = None
    if f["stamped_mill"] and mill_bank is not None and f["landmark"] is not None and f["river"] is not None \
            and f["kind"] == "Watermill":
        w_blk = next((b for b in f["landmark"]["massing"] if b.get("shape") == "wheel"), None)
        if w_blk is not None and w_blk.get("level") is not None:
            ccx, ccz = f["center"]
            f["bank_mill"] = {"bearing": float(mill_bank), "wheel": (float(w_blk["x"]) - ccx, float(w_blk["z"]) - ccz),
                              "r": float(w_blk["r"]), "w": float(w_blk["w"]), "level": float(w_blk["level"])}
            f["river"]["bearing"] = float(mill_bank)
            if f["form"] in ("gorge", "braided"):
                # a gorge (a canyon 6-15 m under the pad) and a braided bed (three channels in a gravel plain) have
                # no bank to stand a wheel on: the mill's reach is the plain meandering river
                f["form"] = "meander"
    return f


_STAGE_BRANCH_SID = None


def _room_ring(poly):
    """Extract the exterior ring [[x, y], ...] from a Room.polygon JSON string, handling both
    poi_generator's list-of-rings [[[x, y], ...]] and a flat ring [[x, y], ...]."""
    if not poly:
        return []
    raw = json.loads(poly) if isinstance(poly, str) else poly
    if isinstance(raw, dict):
        raw = raw.get("coordinates") or []
    if not isinstance(raw, list) or not raw:
        return []
    first = raw[0]
    if isinstance(first, (list, tuple)) and first and isinstance(first[0], (list, tuple)):
        return first
    if isinstance(first, (list, tuple)) and len(first) >= 2 and isinstance(first[0], (int, float)):
        return raw
    return []


def _branch_landmark_local(conn, sid, name, blob, kind, f):
    """Build the exterior landmark block for a branch kind (Windmill, Watermill, Isolated Monastery, Farmstead)
    around its EXISTING interior rooms (generated by poi_generator.generate_house_interior), using the existing
    CONNECTS_TO entrance edge for the door. If the Structure has no rooms yet (never generated), print why and
    return None so the old look stays."""
    from shapely.geometry import Polygon, box as sbox
    from shapely.ops import unary_union
    from db import landmark_plans as lp
    from db import open_country as oc

    room_rows = _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name, r.z_level, r.local_x, r.local_y, r.polygon, r.blob "
        "ORDER BY r.id",
        {"id": sid},
    )
    interior_rows = []
    for rid, rname, z, rlx, rly, poly, rraw in room_rows:
        if rid == f.get("wild_room") or oc._blob(rraw).get("room_role") == "wild":
            continue
        interior_rows.append((rid, str(rname or ""), int(z or 0), rlx, rly, poly, oc._blob(rraw)))
    if not interior_rows:
        print(f"[wild_map] branch structure {sid} ({kind}) has no rooms yet (never generated) — building no exterior")
        return None

    srow = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.local_x, s.local_y", {"id": sid})
    ax = float(srow[0] if srow and srow[0] is not None else 50.0)
    ay = float(srow[1] if srow and srow[1] is not None else 50.0)
    angle = float(blob.get("angle", 0.0) or 0.0)
    th = math.radians(angle)
    ct, st = math.cos(th), math.sin(th)

    def to_local(px, py):
        return (px * ct - py * st + ax, px * st + py * ct + ay)

    def to_plan(lx, ly):
        dx, dy = lx - ax, ly - ay
        return (dx * ct + dy * st, -dx * st + dy * ct)

    def rot(dx, dy):
        return (dx * ct - dy * st, dx * st + dy * ct)

    rooms_p = []
    interior_ids = set()
    for rid, rname, z, rlx, rly, poly, rblob in interior_rows:
        interior_ids.add(rid)
        ring = _room_ring(poly)
        if not ring:
            continue
        pts_p = [to_plan(float(x), float(y)) for x, y in ring]
        rx1 = round(min(p[0] for p in pts_p), 2)
        ry1 = round(min(p[1] for p in pts_p), 2)
        rx2 = round(max(p[0] for p in pts_p), 2)
        ry2 = round(max(p[1] for p in pts_p), 2)
        rooms_p.append({"id": rid, "name": rname, "z": z, "rect": (rx1, ry1, rx2, ry2), "blob": rblob})
    if not rooms_p:
        print(f"[wild_map] branch structure {sid} ({kind}) has no room polygons — building no exterior")
        return None

    # Find the existing entrance room and door point from CONNECTS_TO (never invent a door).
    entrance_room = None
    door_wall = None
    for r_id, path, p_id in _rows(
        conn,
        "MATCH (p:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
        "WHERE r.type = 'Room' RETURN r.id, e.path, p.id ORDER BY p.id, r.id",
        {"s": sid},
    ):
        if r_id not in interior_ids or p_id in interior_ids:
            continue
        pt = json.loads(path)[0] if path else None
        entrance_room = r_id
        if pt is not None and len(pt) >= 2:
            door_wall = (float(pt[0]), float(pt[1]))
        break
    if entrance_room is None:
        r0 = min(rooms_p, key=lambda r: (abs(r["z"]), r["id"]))
        entrance_room = r0["id"]
        door_wall = to_local((r0["rect"][0] + r0["rect"][2]) * 0.5, r0["rect"][1])
    elif door_wall is None:
        r0 = next((r for r in rooms_p if r["id"] == entrance_room), rooms_p[0])
        door_wall = to_local((r0["rect"][0] + r0["rect"][2]) * 0.5, r0["rect"][1])

    door_plan = to_plan(door_wall[0], door_wall[1])
    ground_rooms = [r for r in rooms_p if r["z"] == 0] or rooms_p
    all_rects = [r["rect"] for r in rooms_p]
    gx1, gy1, gx2, gy2 = lp._bbox(all_rects)
    top_z = max(r["z"] for r in rooms_p)
    n_levels = max(1, top_z + 1)

    ext_massing = []
    material = lp.MATERIAL.get(kind, "stone" if kind == "Isolated Monastery" else "timber")

    if kind == "Windmill":
        material = "stone" if _unit(f"{sid}|wm_mat") < 0.5 else "timber"
        for r in sorted(rooms_p, key=lambda r: (r["z"], r["id"])):
            lvl_h = round(lp.STOREY * max(1, r["z"] + 1) - 0.4, 2)
            ext_massing.append(lp._box_block(r["rect"], lvl_h, "slate", ridge="d"))
        cx_p, cy_p = round((gx1 + gx2) * 0.5, 2), round((gy1 + gy2) * 0.5, 2)
        r_base = round(max(gx2 - gx1, gy2 - gy1) * 0.52, 2)
        r_top = round(r_base * 0.78, 2)
        tw_h = round(min(11.8, max(8.5, lp.STOREY * n_levels)) + 1.5 * _unit(f"{sid}|wm_tw_h"), 2)
        tw_h = round(min(11.8, max(8.2, tw_h)), 2)
        ext_massing.append({
            "shape": "tower",
            "x": cx_p,
            "y": cy_p,
            "w": round(r_base * 2.0, 2),
            "d": round(r_base * 2.0, 2),
            "h": tw_h,
            "r_base": r_base,
            "r_top": r_top,
            "roof": "slate",
            "material": material,
        })
        wind_yaw = round(_unit(f"{sid}|wind_yaw") * 360.0, 2)
        rel_yaw = round((wind_yaw - angle) % 360.0, 2)
        rel_rad = math.radians(rel_yaw)
        sail_r = round(6.3 + 2.4 * _unit(f"{sid}|sail_r"), 2)
        hub_h = round(max(6.8, tw_h - 0.9), 2)
        ext_massing.append({
            "shape": "sails",
            "x": round(cx_p + math.sin(rel_rad) * (r_top + 0.35), 2),
            "y": round(cy_p - math.cos(rel_rad) * (r_top + 0.35), 2),
            "yaw": rel_yaw,
            "r": sail_r,
            "hub_h": hub_h,
        })

    elif kind == "Watermill":
        material = "timber"
        box_h = round(lp.STOREY * n_levels - 0.4, 2)
        ext_massing.append(lp._box_block((gx1, gy1, gx2, gy2), box_h, "slate", ridge="d"))
        wheel_r = round(2.15 + 0.70 * _unit(f"{sid}|wheel_r"), 2)
        wheel_w = round(0.85 + 0.30 * _unit(f"{sid}|wheel_w"), 2)
        # Place the wheel on the stream side of the mill box (facing river/beck if present, else the -x wheel-pit wall).
        wb_stream = (f.get("river") or f.get("beck") or {}).get("bearing")
        stream_side = "-x"
        if wb_stream is not None:
            wx_d, wz_d = _dir(float(wb_stream))
            w_px = wx_d * ct + wz_d * st
            w_py = -wx_d * st + wz_d * ct
            cands = (("-x", -w_px), ("+x", w_px), ("+y", w_py))
            stream_side = max(cands, key=lambda c: c[1])[0]
        if stream_side == "+x":
            wx_p = round(gx2 + wheel_w * 0.5 + 0.1, 2)
            wy_p = round((gy1 + gy2) * 0.5, 2)
            wyaw_p = 0.0
        elif stream_side == "+y":
            wx_p = round((gx1 + gx2) * 0.5, 2)
            wy_p = round(gy2 + wheel_w * 0.5 + 0.1, 2)
            wyaw_p = 90.0
        else:
            wx_p = round(gx1 - wheel_w * 0.5 - 0.1, 2)
            wy_p = round((gy1 + gy2) * 0.5, 2)
            wyaw_p = 0.0
        ext_massing.append({
            "shape": "wheel",
            "x": wx_p,
            "y": wy_p,
            "yaw": wyaw_p,
            "r": wheel_r,
            "w": wheel_w,
        })

    elif kind == "Isolated Monastery":
        material = "stone"
        ch_room = next((r for r in ground_rooms if "church" in r["name"].lower() or "abbey" in r["name"].lower()), ground_rooms[0])
        ch_rect = ch_room["rect"]
        ext_massing.append(lp._box_block(ch_rect, round(lp.STOREY * 2.0, 2), "slate", ridge="w"))
        for r in ground_rooms:
            if r["id"] == ch_room["id"]:
                continue
            r_h = round(lp.STOREY * 1.1, 2) if "garth" in r["name"].lower() or "cloister" in r["name"].lower() else round(lp.STOREY * 1.4, 2)
            ext_massing.append(lp._box_block(r["rect"], r_h, "slate"))
        # Bell tower at one end of the church box
        tw_r = round(min(2.6, max(1.8, (ch_rect[3] - ch_rect[1]) * 0.38)), 2)
        tw_h = round(9.8 + 1.8 * _unit(f"{sid}|mon_tw_h"), 2)
        ext_massing.append({
            "shape": "tower",
            "x": round(ch_rect[2] - tw_r, 2),
            "y": round((ch_rect[1] + ch_rect[3]) * 0.5, 2),
            "w": round(tw_r * 2.0, 2),
            "d": round(tw_r * 2.0, 2),
            "h": tw_h,
            "r_base": tw_r,
            "r_top": round(tw_r * 0.92, 2),
            "roof": "slate",
            "material": "stone",
        })
        # Cloister court low stone wall ring ('palisade' with h 1.2 and stone material)
        px1, py1, px2, py2 = round(gx1 - 2.5, 2), round(gy1 - 3.0, 2), round(gx2 + 2.5, 2), round(gy2 + 2.5, 2)
        gate_x = round(min(px2 - 1.5, max(px1 + 1.5, door_plan[0])), 2)
        ext_massing.append({
            "shape": "palisade",
            "x": round((px1 + px2) * 0.5, 2),
            "y": round((py1 + py2) * 0.5, 2),
            "w": round(px2 - px1, 2),
            "d": round(py2 - py1, 2),
            "h": 1.2,
            "roof": "none",
            "material": "stone",
            "ring": [(px1, py1), (px2, py1), (px2, py2), (px1, py2), (px1, py1)],
            "gate": (gate_x, py1),
        })

    elif kind == "Farmstead":
        material = "timber"
        byre_rooms = [r for r in ground_rooms if "byre" in r["name"].lower() or "barn" in r["name"].lower()]
        house_rooms = [r for r in ground_rooms if r not in byre_rooms]
        if house_rooms and byre_rooms:
            h_rect = lp._bbox([r["rect"] for r in house_rooms])
            b_rect = lp._bbox([r["rect"] for r in byre_rooms])
            ext_massing.append(lp._box_block(h_rect, round(lp.STOREY * 1.2, 2), "thatch", ridge="w"))
            ext_massing.append(lp._box_block(b_rect, round(lp.STOREY * 1.45, 2), "thatch", ridge="d"))
        else:
            mid_x = round((gx1 + gx2) * 0.5, 2)
            ext_massing.append(lp._box_block((gx1, gy1, mid_x, gy2), round(lp.STOREY * 1.2, 2), "thatch", ridge="w"))
            ext_massing.append(lp._box_block((mid_x, gy1, gx2, gy2), round(lp.STOREY * 1.45, 2), "thatch", ridge="d"))
        px1, py1, px2, py2 = round(gx1 - 3.2, 2), round(gy1 - 4.0, 2), round(gx2 + 3.2, 2), round(gy2 + 3.2, 2)
        pal_h = round(1.25 + 0.22 * _unit(f"{sid}|farm_pal_h"), 2)
        gate_x = round(min(px2 - 1.5, max(px1 + 1.5, door_plan[0])), 2)
        ext_massing.append({
            "shape": "palisade",
            "x": round((px1 + px2) * 0.5, 2),
            "y": round((py1 + py2) * 0.5, 2),
            "w": round(px2 - px1, 2),
            "d": round(py2 - py1, 2),
            "h": pal_h,
            "roof": "none",
            "material": "timber",
            "ring": [(px1, py1), (px2, py1), (px2, py2), (px1, py2), (px1, py1)],
            "gate": (gate_x, py1),
        })

    # Ensure every room's footprint is 100% covered by the box blocks in ext_massing.
    box_polys = [
        sbox(b["x"] - b["w"] * 0.5, b["y"] - b["d"] * 0.5, b["x"] + b["w"] * 0.5, b["y"] + b["d"] * 0.5)
        for b in ext_massing if b.get("shape") == "box"
    ]
    covered = unary_union(box_polys) if box_polys else Polygon()
    for r in rooms_p:
        rp = sbox(*r["rect"])
        if not covered.buffer(1e-3).covers(rp):
            ext_massing.append(lp._box_block(r["rect"], round(lp.STOREY * max(1, r["z"] + 1) - 0.4, 2), lp.ROOF.get(kind, "thatch")))
            covered = unary_union([covered, rp])

    ext_footprint = [(gx1, gy1), (gx2, gy1), (gx2, gy2), (gx1, gy2)]
    massing = []
    for b in ext_massing:
        cx_b, cz_b = to_local(b["x"], b["y"])
        out = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in b.items()
               if k not in ("x", "y", "low_dir", "ring", "gate", "yaw")}
        b_yaw = round((angle + float(b["yaw"])) % 360.0, 3) if "yaw" in b else round(angle, 3)
        out.update({"x": round(cx_b, 3), "z": round(cz_b, 3), "yaw": b_yaw})
        if "low_dir" in b:
            ldx, ldz = rot(*b["low_dir"])
            out["low_dir"] = [round(ldx, 4), round(ldz, 4)]
        if "ring" in b:
            out["ring"] = [[round(ux, 3), round(uz, 3)] for ux, uz in (to_local(px, py) for px, py in b["ring"])]
        if "gate" in b and b["gate"] is not None:
            gx, gz = to_local(b["gate"][0], b["gate"][1])
            out["gate"] = [round(gx, 3), round(gz, 3)]
        massing.append(out)
    door = to_local(*door_plan)
    ddx, ddz = rot(0.0, -1.0)
    return {
        "kind": kind, "yaw": round(angle, 3), "door": door, "door_dir": (ddx, ddz),
        "footprint": [to_local(x, y) for x, y in ext_footprint], "massing": massing,
        "material": material, "pens": [], "trail": None,
        "centre": to_local((gx1 + gx2) * 0.5, (gy1 + gy2) * 0.5),
        "door_wall": [round(door_wall[0], 3), round(door_wall[1], 3)],
        "entrance_room": entrance_room,
    }


def _landmark_local(conn, host_id, name, blob, kind, f):
    """The landmark block in the host's local frame, from the plan its rooms were emitted from (re-planned:
    the same kind, key, headcount and water bearing give the same plan), or, when the minted rooms are not
    that plan's (an old save built before the spike's plans), a box over its ground-floor rooms."""
    from db import landmark_plans as lp
    from db import open_country as oc
    host = blob.get("wild_host") if isinstance(blob.get("wild_host"), dict) else {}
    angle = float(blob.get("angle", 0.0) or 0.0)
    ax, ay = f["anchor"]
    th = math.radians(angle)
    ct, st = math.cos(th), math.sin(th)

    def to_local(px, py):
        return (px * ct - py * st + ax, px * st + py * ct + ay)

    def rot(dx, dy):
        return (dx * ct - dy * st, dx * st + dy * ct)

    ext = None
    kit_info = {}
    if kind in lp.PLANNERS:
        headcount = 0 if oc.is_unpeopled(blob, name) else oc.headcount_for(kind)
        minted_v = {}
        for rid, rraw, z in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                                        "WHERE r.type = 'Room' RETURN r.id, r.blob, r.z_level ORDER BY r.id",
                                  {"id": host_id}):
            rb = oc._blob(rraw)
            k = rb.get("plan_key")
            if k:
                minted_v[k] = (int(z or 0), int(rb.get("plan_version") or 0))
        minted = {k: z for k, (z, _v) in minted_v.items()}
        # the plan the rooms came from, v1 for a landmark minted before P1 (landmark_plans.replan): its exterior stays
        # what it was on every later visit
        plan = lp.replan(kind, host_id, headcount, f["meta"].get("water_bearing"), blob, minted_v)
        if minted and minted == {r["key"]: r["z"] for r in plan["rooms"]}:
            ext = lp.exterior_of(plan)
            # the rooms' wall kit, for the outside walls to be painted to match (P1 F8): a STAMPED v2 landmark only
            if lp.landmark_opts_of(blob, kind) is not None:
                kit_info = lp.exterior_kits(plan)
    if ext is None:
        rects = []
        for rid, poly, z in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                                        "WHERE r.type = 'Room' AND r.z_level = 0 RETURN r.id, r.polygon, r.z_level "
                                        "ORDER BY r.id", {"id": host_id}):
            if rid == f["wild_room"]:
                continue
            ring = _room_ring(poly)
            if not ring:
                continue
            # back into the plan frame
            pts = [((x - ax) * ct + (y - ay) * st, -(x - ax) * st + (y - ay) * ct) for x, y in ring]
            rects.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts),
                          max(p[1] for p in pts)))
        if not rects:
            return None
        x1, y1, x2, y2 = lp._bbox(rects)
        door = host.get("door_plan") or ((x1 + x2) / 2.0, y1)
        ext = {"material": lp.MATERIAL.get(kind, "timber"), "pens": [], "props": [], "trail": None,
               "massing": [lp._box_block((x1, y1, x2, y2), lp.STOREY - 0.4, lp.ROOF.get(kind, "thatch"))],
               "door": tuple(door), "footprint": [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]}
    is_beach_shack = (
        kind == "Fishing Shack"
        and f.get("coast") is not None
        and (f["coast"]["kind"] == "beach" or f.get("form") in ("dunes", "strand_bluff", "stream_mouth"))
    )
    ext_massing = [dict(b) for b in ext["massing"]]
    ext_footprint = list(ext["footprint"])
    if kind == "Mine Shaft":
        has_slope = float(f["tilt"][0]) >= 0.01 or f["biome"] in ("Hills", "Foothills", "Mountainside", "Highland Pass")
        if not has_slope:
            ext_massing = [b for b in ext_massing if b.get("shape") != "adit"]
    elif kind == "Alpine Cabin":
        b_box = next((b for b in ext_massing if b.get("shape") == "box"), None)
        b_lt = next((b for b in ext_massing if b.get("shape") == "lean_to"), None)
        if b_box is not None and b_lt is not None:
            up_u, up_v = _dir((float(f["tilt"][1]) + 180.0) % 360.0)
            up_px = up_u * ct + up_v * st
            up_py = -up_u * st + up_v * ct
            bx1 = b_box["x"] - b_box["w"] * 0.5
            by1 = b_box["y"] - b_box["d"] * 0.5
            bx2 = b_box["x"] + b_box["w"] * 0.5
            by2 = b_box["y"] + b_box["d"] * 0.5
            lw = max(float(b_lt["w"]), float(b_lt["d"]))
            ld = min(float(b_lt["w"]), float(b_lt["d"]))
            side_s = 1.0 if ext["door"][0] < 0.0 else -1.0
            cands = (
                (up_py + 0.05, b_lt["x"], by2 + ld * 0.5, lw, ld, (0.0, 1.0)),
                (up_px, bx2 + ld * 0.5, 0.0, ld, lw, (1.0, 0.0)),
                (-up_px, bx1 - ld * 0.5, 0.0, ld, lw, (-1.0, 0.0)),
                (-up_py - 0.15, side_s * 2.8, by1 - ld * 0.5, min(lw, 3.6), ld, (0.0, -1.0)),
            )
            _sc, lx_p, ly_p, lw_p, ld_p, ldir_p = max(cands, key=lambda c: c[0])
            b_lt.update({"x": round(lx_p, 2), "y": round(ly_p, 2), "w": round(lw_p, 2),
                         "d": round(ld_p, 2), "low_dir": ldir_p})
            fx1 = min(bx1, lx_p - lw_p * 0.5)
            fy1 = min(by1, ly_p - ld_p * 0.5)
            fx2 = max(bx2, lx_p + lw_p * 0.5)
            fy2 = max(by2, ly_p + ld_p * 0.5)
            ext_footprint = [(fx1, fy1), (fx2, fy1), (fx2, fy2), (fx1, fy2)]
    massing = []
    for b in ext_massing:
        cx, cz = to_local(b["x"], b["y"])
        out = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in b.items()
               if k not in ("x", "y", "low_dir", "ring", "gate", "yaw")}
        b_yaw = round((angle + float(b["yaw"])) % 360.0, 3) if "yaw" in b else round(angle, 3)
        out.update({"x": round(cx, 3), "z": round(cz, 3), "yaw": b_yaw})
        if "low_dir" in b:
            ldx, ldz = rot(*b["low_dir"])
            out["low_dir"] = [round(ldx, 4), round(ldz, 4)]
        if "ring" in b:
            out["ring"] = [[round(ux, 3), round(uz, 3)] for ux, uz in (to_local(px, py) for px, py in b["ring"])]
        if "gate" in b and b["gate"] is not None:
            gx, gz = to_local(b["gate"][0], b["gate"][1])
            out["gate"] = [round(gx, 3), round(gz, 3)]
        if is_beach_shack and out.get("shape") == "jetty":
            out["shape"] = "slip"
            out["deck_y"] = 0.0
            out["h"] = 0.2
        massing.append(out)
    door = to_local(*ext["door"])
    ddx, ddz = rot(0.0, -1.0)
    return {
        "kind": kind, "yaw": round(angle, 3), "door": door, "door_dir": (ddx, ddz),
        "footprint": [to_local(x, y) for x, y in ext_footprint], "massing": massing,
        "material": ext["material"],
        "pens": [{"poly": [to_local(x, y) for x, y in ((p["rect"][0], p["rect"][1]), (p["rect"][2], p["rect"][1]),
                                                       (p["rect"][2], p["rect"][3]), (p["rect"][0], p["rect"][3]))],
                  "gate": to_local(*p["gate"]) if p.get("gate") else None} for p in ext["pens"]],
        "trail": to_local(*ext["trail"]) if ext.get("trail") else None,
        "centre": to_local(0.0, 0.0),
        "door_wall": host.get("door_wall"), "entrance_room": host.get("entrance"),
        # `kit` (and `kit_upper` where the upper storey wears another) only for a stamped v2 landmark whose rooms are
        # kit-walled: the client paints the outside walls to match the inside. Absent: paint from `material`.
        **kit_info,
    }


# ---------------------------------------------------------------------------
# THE SCULPT
# ---------------------------------------------------------------------------
def _natural(f, U, V):
    spec = TERRAIN[f["biome"]]
    key = f["key"]
    h = np.zeros((SIDE, SIDE), dtype=np.float64)
    for lam, w, ridged in spec["oct"]:
        n = _noise2(key, lam)
        if ridged:
            n = (1.0 - np.abs(n)) ** 2 * 2.0 - 1.0
        h += w * n
    R = np.hypot(U, V)
    if f["hilltop"]:
        h += 1.2 * (1.0 - _smooth(0.0, 260.0, R))
    disc = R <= 250.0
    span = float(h[disc].max() - h[disc].min())
    if span > 1e-9:
        h *= f["amp"] / span
    g, aspect = f["tilt"]
    dx, dz = _dir(aspect)
    h -= g * (U * dx + V * dz)           # the land FALLS toward the aspect
    h -= h[SIDE // 2, SIDE // 2]         # the datum: the centre is y = 0
    return h, R


def _far_plane(h, U, V, R):
    """The plane (a + b u + c v) fitted to the land in the ring 160-280 m: the far land's level."""
    ring = (R >= 160.0) & (R <= 280.0)
    A = np.stack([np.ones(int(ring.sum())), U[ring], V[ring]], axis=1)
    coef, *_r = np.linalg.lstsq(A, h[ring], rcond=None)
    return float(coef[0]), float(coef[1]), float(coef[2])


def _coast(f, h, U, V, notes):
    from scipy.ndimage import distance_transform_edt
    from shapely.geometry import Polygon, box
    c = f["coast"]
    key = f["key"]
    form = f.get("form")
    clear_r = float(f["site"]["clear_r"]) if f.get("site") else 0.0
    nx, nz = _dir(c["bearing"])
    S = U * nx + V * nz
    T = -U * nz + V * nx
    big = {"cliff": 22.0, "beach": 10.0, "shore": 8.0, "lake": 6.0}[c["kind"]]
    small = {"cliff": 3.0, "beach": 1.0, "shore": 2.0, "lake": 1.0}[c["kind"]]

    t_head = -18.0 + 36.0 * _unit(f"{key}|head|t")
    w_head = 40.0 + 40.0 * _unit(f"{key}|head|w")
    p_head = 26.0 + 24.0 * _unit(f"{key}|head|p")
    bay_d = 32.0 + 24.0 * _unit(f"{key}|bay|d")
    is_cove_lm = (not f.get("point_scene")) and f.get("kind") == "Smuggler's Cove"
    is_shack_lm = (not f.get("point_scene")) and f.get("kind") == "Fishing Shack"

    def wob(t):
        t = np.asarray(t, dtype=np.float64)
        w = big * _noise1(f"{key}|coast", 160.0, t) + small * _noise1(f"{key}|coast", 25.0, t)
        w0 = big * _noise1(f"{key}|coast", 160.0, [0.0])[0] + small * _noise1(f"{key}|coast", 25.0, [0.0])[0]
        base_w = w - w0 * np.exp(-(t / 80.0) ** 2)
        if f["biome"] in ("Coastline", "Cliffs") and c["kind"] != "cliff":
            if form == "headland":
                t_hd = (110.0 if t_head >= 0 else -110.0) if is_shack_lm else t_head
                prom = (p_head * np.exp(-((t - t_hd) / (w_head * 0.5)) ** 2)
                        - p_head * 0.25 * (1.0 - np.exp(-((t - t_hd) / (w_head * 0.9)) ** 2)))
                if is_shack_lm:
                    prom = prom * (1.0 - np.exp(-(t / 55.0) ** 2))
                base_w = base_w + prom
            elif form == "bay":
                base_w = base_w + bay_d * (1.0 - np.exp(-(t / 120.0) ** 2))
        return base_w

    min_edge = 6.0 if is_shack_lm else max(28.0, clear_r + 18.0)
    tl = np.arange(-460.0, 460.0 + 0.1, 4.0)
    el = np.maximum(min_edge, c["dist"] + wob(tl))
    edge = np.maximum(min_edge, c["dist"] + wob(T.ravel()).reshape(T.shape))
    E = S - edge
    # the land's own height along the edge line, inside the map (the cliff top, the dune line)
    lu, lv = el * nx - tl * nz, el * nz + tl * nx
    inside = (np.abs(lu) < HALF_MAP - 2) & (np.abs(lv) < HALF_MAP - 2)
    kind = c["kind"]
    if kind == "cliff":
        side_c = 1.0 if _unit(f"{key}|cove|side") >= 0.5 else -1.0
        # R1: Irregular edge in plan with 60 m octave for headlands/bays and 3-5 narrow gullies
        n_gullies = 3 + int(_unit(f"{key}|gullies|count") * 3)
        gullies = []
        for k in range(n_gullies):
            u_pos = _unit(f"{key}|gully|{k}|pos")
            t_pos = -240.0 + 480.0 * u_pos
            if abs(t_pos) < 35.0:
                t_pos += 45.0 if t_pos >= 0 else -45.0
            if is_cove_lm and -35.0 <= side_c * t_pos <= 95.0:
                t_pos = -side_c * max(55.0, abs(t_pos))
            depth = 6.0 + 6.0 * _unit(f"{key}|gully|{k}|depth")
            width = 5.0 + 3.0 * _unit(f"{key}|gully|{k}|width")
            gullies.append((t_pos, depth, width))

        wf0_cove = max(4.0, float(8.0 + 3.5 * (0.5 + 0.5 * _noise1(f"{key}|wf", 90.0, [0.0])[0])
                                  + 3.0 * _noise1(f"{key}|buttress", 35.0, [0.0])[0]))
        c_dist_cliff = (-2.5 - wf0_cove) if is_cove_lm else c["dist"]
        min_edge_cliff = -45.0 if is_cove_lm else min_edge

        def cliff_edge(t):
            t_arr = np.asarray(t, dtype=np.float64)
            is_1d = t_arr.ndim == 1
            t_flat = t_arr if is_1d else t_arr.ravel()
            # 160 m (big ~22 m), 60 m (headlands and bays), 25 m (small 3 m) octaves
            w = (22.0 * _noise1(f"{key}|coast", 160.0, t_flat)
                 + 8.0 * _noise1(f"{key}|coast", 60.0, t_flat)
                 + 3.0 * _noise1(f"{key}|coast", 25.0, t_flat))
            w0 = (22.0 * _noise1(f"{key}|coast", 160.0, [0.0])[0]
                  + 8.0 * _noise1(f"{key}|coast", 60.0, [0.0])[0]
                  + 3.0 * _noise1(f"{key}|coast", 25.0, [0.0])[0])
            wob_c = w - w0 * np.exp(-(t_flat / 80.0) ** 2)
            if is_cove_lm:
                wob_c = wob_c * _smooth(90.0, 145.0, np.abs(t_flat - side_c * 35.0))
            elif f["biome"] == "Coastline" and form == "headland":
                wob_c = wob_c + p_head * 0.6 * np.exp(-((t_flat - t_head) / (w_head * 0.5)) ** 2)
            gully_cut = np.zeros_like(t_flat)
            for t_pos, depth, width in gullies:
                gully_cut += depth * np.exp(-((t_flat - t_pos) / width) ** 2)
            out_edge = np.maximum(min_edge_cliff, c_dist_cliff + wob_c - gully_cut)
            return out_edge if is_1d else out_edge.reshape(t_arr.shape)

        el = cliff_edge(tl)
        edge = cliff_edge(T)
        E = S - edge
        # the land's own height along the edge line, inside the map (the cliff top, the dune line)
        lu, lv = el * nx - tl * nz, el * nz + tl * nx
        inside = (np.abs(lu) < HALF_MAP - 2) & (np.abs(lv) < HALF_MAP - 2)

        top_ref = float(np.median(_sample(h, lu[inside], lv[inside]))) if inside.any() else 0.0
        drop = min(82.0, max(38.0, 32.0 + (f["elev_r"] - 3.0) * 6.0))
        sl = top_ref - drop

        # Face depth modulation with buttresses/recesses (_noise1, 35 m wavelength, +-3 m)
        wf_base = 8.0 + 3.5 * (0.5 + 0.5 * _noise1(f"{key}|wf", 90.0, T.ravel()).reshape(T.shape))
        wf_base += 3.0 * _noise1(f"{key}|buttress", 35.0, T.ravel()).reshape(T.shape)
        wf_base = np.maximum(4.0, wf_base)

        wfl_base = 8.0 + 3.5 * (0.5 + 0.5 * _noise1(f"{key}|wf", 90.0, tl))
        wfl_base += 3.0 * _noise1(f"{key}|buttress", 35.0, tl)
        wfl_base = np.maximum(4.0, wfl_base)

        th = 7.0 + 7.0 * (0.5 + 0.5 * _noise1(f"{key}|talus", 70.0, T.ravel()).reshape(T.shape))
        thl = 7.0 + 7.0 * (0.5 + 0.5 * _noise1(f"{key}|talus", 70.0, tl))
        if is_cove_lm:
            th = np.maximum(th, 11.5)
            thl = np.maximum(thl, 11.5)
        foot = sl + 0.8 + th

        # Undulating top (~3 m noise at 140 m faded by _smooth(-60, 0, E)) and rounded lip (-2.5 m convex roll)
        top_undulation = 3.0 * _noise1(f"{key}|toprise", 140.0, T.ravel()).reshape(T.shape)
        toprise = top_undulation * _smooth(-60.0, 0.0, E)
        roll = 2.5 * (np.clip((E + 5.0) / 5.0, 0.0, 1.0) ** 2)

        land = E < 0
        out = h.copy()
        out[land] += toprise[land] - roll[land]

        # Top edge of the face matches the lip roll height
        top = h + top_undulation - 2.5

        # Slumped section: 30-50 m stretch of T where the face is a 40-50 deg slope instead of a sheer step
        slump_len = 30.0 + 20.0 * _unit(f"{key}|slump|len")
        slump_deg = 40.0 + 10.0 * _unit(f"{key}|slump|deg")
        u_slump = _unit(f"{key}|slump|pos")
        t_slump = -180.0 + 360.0 * u_slump
        if abs(t_slump) < (65.0 if is_cove_lm else 40.0):
            t_slump += (75.0 if is_cove_lm else 50.0) if t_slump >= 0 else -(75.0 if is_cove_lm else 50.0)
        if is_cove_lm and -45.0 <= side_c * t_slump <= 115.0:
            t_slump = -side_c * max(90.0, abs(t_slump))

        hw_slump = slump_len / 2.0
        w_slump = 1.0 - _smooth(hw_slump * 0.7, hw_slump * 1.3, np.abs(T - t_slump))
        w_slump_l = 1.0 - _smooth(hw_slump * 0.7, hw_slump * 1.3, np.abs(tl - t_slump))

        slump_wf = np.maximum(wf_base, (top - foot) / math.tan(math.radians(slump_deg)))
        wf = (1.0 - w_slump) * wf_base + w_slump * slump_wf

        slump_wfl = np.maximum(wfl_base, (drop - 0.8 - thl) / math.tan(math.radians(slump_deg)))
        wfl = (1.0 - w_slump_l) * wfl_base + w_slump_l * slump_wfl

        rough = 0.6 * _noise2(f"{key}|rock", 6.0)

        # R2 Task 2: Shingle cove in ONE bay furthest landward within |T| between 60 and 220 (or at T=0 for Smuggler's Cove)
        if is_cove_lm:
            t_cove = 0.0
            cove_len = 28.0
        else:
            t_cands = np.concatenate([np.arange(-220.0, -60.0 + 0.1, 2.0), np.arange(60.0, 220.0 + 0.1, 2.0)])
            edge_cands = cliff_edge(t_cands)
            t_cove = float(t_cands[int(np.argmin(edge_cands))])
            cove_len = 25.0 + 15.0 * _unit(f"{key}|cove|len")

        hw_cove = cove_len / 2.0
        w_cove = 1.0 - _smooth(hw_cove * 0.7, hw_cove, np.abs(T - t_cove))
        w_cove_l = 1.0 - _smooth(hw_cove * 0.7, hw_cove, np.abs(tl - t_cove))

        # Cove centre in map local coordinates (u = s*nx - t*nz, v = s*nz + t*nx)
        edge_cove = float(cliff_edge(np.array([t_cove]))[0])
        wf_base_cove = max(4.0, float(8.0 + 3.5 * (0.5 + 0.5 * _noise1(f"{key}|wf", 90.0, [t_cove])[0])
                                      + 3.0 * _noise1(f"{key}|buttress", 35.0, [t_cove])[0]))
        thl_cove = float(7.0 + 7.0 * (0.5 + 0.5 * _noise1(f"{key}|talus", 70.0, [t_cove])[0]))
        w_slump_cove = 1.0 - _smooth(hw_slump * 0.7, hw_slump * 1.3, abs(t_cove - t_slump))
        slump_wf_cove = max(wf_base_cove, (drop - 0.8 - thl_cove) / math.tan(math.radians(slump_deg)))
        wf_cove = (1.0 - w_slump_cove) * wf_base_cove + w_slump_cove * slump_wf_cove
        s_cove = edge_cove + wf_cove + (1.5 if is_cove_lm else 6.0)
        u_cove = s_cove * nx - t_cove * nz
        v_cove = s_cove * nz + t_cove * nx
        notes["cove"] = (float(u_cove), float(v_cove))

        # R2 Task 1: Wave-cut shelf 4-9 m wide from talus toe outward
        w_shelf = np.clip(4.0 + 5.0 * (0.5 + 0.5 * _noise1(f"{key}|shelf", 50.0, T.ravel()).reshape(T.shape)), 4.0, 9.0)
        w_shelf_l = np.clip(4.0 + 5.0 * (0.5 + 0.5 * _noise1(f"{key}|shelf", 50.0, tl)), 4.0, 9.0)

        face = (E >= 0) & (E < wf)
        fr = np.clip(E / wf, 0.0, 1.0)
        q = fr * 3.0
        g_strata = (np.floor(q) + _smooth(0.35, 1.0, q - np.floor(q))) / 3.0
        g_slump = fr
        g = (1.0 - w_slump) * g_strata + w_slump * g_slump
        yf = top - (top - foot) * g + rough

        toe = wf + th / 0.7
        tal = (E >= wf) & (E < toe)
        yt = foot - (E - wf) * 0.7 + 0.5 * rough

        shelf_outer = toe + w_shelf
        shelf = (E >= toe) & (E < shelf_outer)
        fr_s = np.clip((E - toe) / np.maximum(0.1, w_shelf), 0.0, 1.0)
        y_shelf = np.clip((sl + 0.8) - 1.4 * fr_s + 0.25 * rough, sl - 0.6, sl + 0.8)

        sea = E >= shelf_outer
        ys = np.maximum(sl - 0.6 - (E - shelf_outer) * 0.12, sl - 14.0)

        # Normal cliff profile: face -> talus -> shelf -> seabed
        y_cliff = np.zeros_like(h)
        y_cliff[face] = yf[face]
        y_cliff[tal] = yt[tal]
        y_cliff[shelf] = y_shelf[shelf]
        y_cliff[sea] = ys[sea]

        # Cove profile: face behind bank -> 12 m sloped shingle bank -> seabed
        y_cove = np.zeros_like(h)
        yf_cove = top - (top - (sl + 2.5)) * g + (1.0 - 0.8 * fr) * rough
        y_cove[face] = yf_cove[face]

        bank = (E >= wf) & (E < wf + 12.0)
        fr_bank = np.clip((E - wf) / 12.0, 0.0, 1.0)
        y_bank = np.clip((sl + 2.5) - 3.0 * fr_bank + 0.2 * rough, sl - 0.5, sl + 2.5)
        y_cove[bank] = y_bank[bank]

        sea_cove = E >= wf + 12.0
        ys_cove = np.maximum(sl - 0.5 - (E - wf - 12.0) * 0.12, sl - 14.0)
        y_cove[sea_cove] = ys_cove[sea_cove]

        # Smooth blend of normal cliff and cove across E >= 0
        mask_coast = E >= 0
        out[mask_coast] = (1.0 - w_cove[mask_coast]) * y_cliff[mask_coast] + w_cove[mask_coast] * y_cove[mask_coast]

        # R2 Task 3: Waterline moves to shelf's outer edge, and cove bank's waterline in the cove
        wl_shelf = el + wfl + thl / 0.7 + w_shelf_l
        wl_cove = el + wfl + (11.0 if is_cove_lm else 10.0)
        wl = (1.0 - w_cove_l) * wl_shelf + w_cove_l * wl_cove

        if is_cove_lm:
            # Switchback path ("to": "cove") cut into the cliff face from cliff top down to the shingle cove:
            # starts at the cliff top through a gentle notch (first leg), then 4 traverse legs on the cliff face
            # separated by flat turn landings (4.2 m steps in E so adjacent 3 m ledges never overlap), finishing
            # on the cove's shingle at the cave mouth (every leg slope <= 1 in 3).
            t_near = side_c * 15.0
            t_far = side_c * max(76.0, round(15.0 + drop * 0.90, 1))
            t_top = side_c * 29.0
            st_nodes = [
                (float(np.interp(t_top, tl, el)) - 5.5, t_top),       # k=0: cliff-top track end (E = -5.5)
                (float(np.interp(t_near, tl, el)) + 0.6, t_near),     # k=1: end of first leg at cliff lip (E = +0.6)
                (float(np.interp(t_far, tl, el)) + 1.8, t_far),       # traverse 1 end
                (float(np.interp(t_far, tl, el)) + 6.0, t_far),       # landing 1 end
                (float(np.interp(t_near, tl, el)) + 7.2, t_near),     # traverse 2 end
                (float(np.interp(t_near, tl, el)) + 11.4, t_near),    # landing 2 end
                (float(np.interp(t_far, tl, el)) + 12.6, t_far),      # traverse 3 end
                (float(np.interp(t_far, tl, el)) + 16.8, t_far),      # landing 3 end
                (float(np.interp(t_near, tl, el)) + 18.0, t_near),    # traverse 4 end at cliff foot beside cove
            ]
            cove_pts = [
                (round(float(s_p * nx - t_p * nz), 2), round(float(s_p * nz + t_p * nx), 2))
                for s_p, t_p in st_nodes
            ]
            cove_pts.append((0.0, 0.0))
            cove_pts.append((round(float(-1.5 * nx), 2), round(float(-1.5 * nz), 2)))
            notes["cove_path"] = cove_pts
            notes["cove_top"] = cove_pts[0]

        notes["cliff_line"] = [(float(a), float(b)) for a, b in zip(lu, lv)]
        notes["face"] = (E >= -0.5) & (E < wf + 0.5)
        notes["talus"] = tal & (w_cove < 0.5)
        notes["shelf"] = shelf & (w_cove < 0.5)
    else:
        if kind == "beach":
            if form == "dunes":
                wb_ = min(26.0 + 6.0 * _unit(f"{key}|beachw"), max(25.5, c["dist"] - 32.0))
                sb = 1.0 / (20.0 + 10.0 * _unit(f"{key}|beachs"))
                wd = 104.0 + 16.0 * _unit(f"{key}|dunew")
            elif form == "strand_bluff":
                wb_ = 25.5 + 4.0 * _unit(f"{key}|beachw")
                sb = 1.0 / (20.0 + 8.0 * _unit(f"{key}|beachs"))
                wd = 15.0 + 4.0 * _unit(f"{key}|dunew")
            else:
                wb_ = 32.0 + 14.0 * _unit(f"{key}|beachw")
                sb = 1.0 / (18.0 + 10.0 * _unit(f"{key}|beachs"))
                wd = 35.0 + 25.0 * _unit(f"{key}|dunew")
        elif kind == "shore":
            if form == "bay":
                wb_ = 22.0 + 10.0 * _unit(f"{key}|bay|w")
                sb = 0.04 if f.get("kind") in LOW_COAST_KINDS else 0.055
                wd = 28.0
            elif form == "salt_marsh":
                wb_, sb, wd = 10.0, 0.04, 22.0
            elif form == "headland":
                wb_, sb, wd = 10.0, 0.28, 22.0
            else:
                wb_, sb, wd = 9.0, 0.22, 20.0
        else:
            wb_, sb, wd = 12.0, 0.11, 18.0
        ref_s = el - wb_ - wd
        ru, rv = ref_s * nx - tl * nz, ref_s * nz + tl * nx
        ok = (np.abs(ru) < HALF_MAP - 2) & (np.abs(rv) < HALF_MAP - 2)
        if f.get("kind") in LOW_COAST_KINDS and f.get("site") is not None:
            top_ref = float(np.median(h[np.hypot(U, V) <= float(f["site"]["pad_r"])]))
        else:
            top_ref = float(np.median(_sample(h, ru[ok], rv[ok]))) if ok.any() else 0.0
        if kind == "beach" and form == "strand_bluff":
            bluff_h = 6.0 + 6.0 * _unit(f"{key}|bluff|h")
            y_top = top_ref - bluff_h
        elif form == "salt_marsh":
            y_top = top_ref - 0.3
        elif f.get("kind") in LOW_COAST_KINDS:
            y_top = top_ref - 0.4
        else:
            y_top = top_ref - (1.0 if (kind == "beach" or form == "bay") else 0.4)
        sl = y_top - wb_ * sb
        out = h.copy()
        sea = E > 0
        out[sea] = np.maximum(sl - E[sea] * (0.025 if (kind == "beach" or form == "bay") else 0.08), sl - 10.0)
        ramp = (E <= 0) & (E >= -wb_)
        out[ramp] = sl + (-E[ramp]) * sb
        band = (E < -wb_) & (E >= -wb_ - wd)
        tb = _smooth(-wb_, -wb_ - wd, E)          # 0 at the beach top, 1 at the land
        if kind == "beach" and form == "strand_bluff":
            # A narrow strand (25.5-29.5 m) under a 6-12 m earth bluff that the road stays on top of
            base = y_top + bluff_h * tb
            out[band] = base[band]
            inland = E < -wb_ - wd
            tb2 = _smooth(-wb_ - wd, -wb_ - wd - 28.0, E)
            out[inland] = (top_ref + (h - top_ref) * tb2)[inland]
            notes["bluff_E"] = E + wb_ + wd
            notes["face"] = (E < -wb_ + 1.0) & (E >= -wb_ - wd - 1.0)
        elif kind == "beach" and form == "dunes":
            # Foredune ridge 3-6 m high parallel to the shore behind the beach, then 2-3 rows of hummocky
            # dunes 2-5 m with blowouts (bowl hollows) and slacks (flat damp hollows) between, falling to
            # the land with no dune slope steeper than 1 in 2.
            d_in = np.clip(-E - wb_, 0.0, wd)
            r0 = _smooth(0.0, 15.0, d_in) * (1.0 - _smooth(15.0, 30.0, d_in))
            h0 = (3.65 + 1.05 * _unit(f"{key}|foredune|h")
                  + 0.35 * _noise1(f"{key}|fore_wob", 70.0, T.ravel()).reshape(T.shape))
            r1 = _smooth(36.0, 51.0, d_in) * (1.0 - _smooth(51.0, 66.0, d_in))
            hm1 = 0.55 + 0.45 * np.clip(0.5 + 0.5 * _noise2(f"{key}|dhm1", 38.0), 0.0, 1.0)
            h1 = (2.8 + 1.5 * _unit(f"{key}|dune1|h")) * hm1
            r2 = _smooth(70.0, 84.0, d_in) * (1.0 - _smooth(84.0, 98.0, d_in))
            hm2 = 0.55 + 0.45 * np.clip(0.5 + 0.5 * _noise2(f"{key}|dhm2", 36.0), 0.0, 1.0)
            h2 = (2.2 + 1.4 * _unit(f"{key}|dune2|h")) * hm2
            dune_h = h0 * r0 + h1 * r1 + h2 * r2
            # Wind-scoured bowl blowouts in the dune rows (away from T = 0 so the central profile keeps its foredune)
            bowl_slots = (-95.0, 85.0, -165.0, 155.0)
            for k_bw, b_slot in enumerate(bowl_slots):
                t_bw = b_slot + (-12.0 + 24.0 * _unit(f"{key}|blow|{k_bw}|t"))
                d_bw = (15.0 if k_bw % 2 == 0 else 51.0) + (-4.0 + 8.0 * _unit(f"{key}|blow|{k_bw}|d"))
                rd_bw = 12.0 + 3.0 * _unit(f"{key}|blow|{k_bw}|rd")
                rt_bw = 16.0 + 6.0 * _unit(f"{key}|blow|{k_bw}|rt")
                bowl = np.clip(1.0 - ((d_in - d_bw) / rd_bw) ** 2 - ((T - t_bw) / rt_bw) ** 2, 0.0, 1.0) ** 1.5
                dune_h = dune_h * (1.0 - 0.72 * bowl)
            # Flat damp slacks between the ridges
            slack1 = _smooth(28.0, 32.0, d_in) * (1.0 - _smooth(34.0, 38.0, d_in))
            slack2 = _smooth(64.0, 67.0, d_in) * (1.0 - _smooth(69.0, 72.0, d_in))
            slack_h = 0.15 * (slack1 + slack2)
            if clear_r > 0.0:
                dune_h = dune_h * _smooth(clear_r + 2.0, clear_r + 28.0, np.hypot(U, V))
            elif f.get("landmark") is not None:
                dune_h = dune_h * _smooth(16.0, 34.0, np.hypot(U, V))
            else:
                dune_h = dune_h * _smooth(4.0, 12.0, np.hypot(U, V))
            tb_in = _smooth(wd - 26.0, wd, d_in)
            tail_fade = 1.0 - _smooth(wd - 14.0, wd, d_in)
            base = y_top + (h - y_top) * tb_in + (dune_h + slack_h) * tail_fade
            out[band] = base[band]
        else:
            base = y_top + (h - y_top) * tb
            if kind == "beach" or form == "bay":
                dn = _noise2(f"{key}|dune", 26.0)
                dn = np.clip(1.0 - np.abs(dn), 0.0, 1.0) ** 1.5
                amp = 1.5 + 2.0 * _unit(f"{key}|duneh")
                bump = np.sin(np.pi * np.clip((-E - wb_) / wd, 0.0, 1.0))
                if clear_r > 0.0:
                    bump = bump * _smooth(clear_r, clear_r + 28.0, np.hypot(U, V))
                base = base + amp * dn * bump
            out[band] = base[band]
        if f["biome"] in ("Coastline", "Cliffs") and c["kind"] != "cliff":
            if form == "headland":
                t_hp = (110.0 if t_head >= 0 else -110.0) if is_shack_lm else t_head
                h_prom = ((2.5 + 3.0 * _unit(f"{key}|head|h"))
                          * np.exp(-((T - t_hp) / (w_head * 0.6)) ** 2)
                          * (1.0 - _smooth(-90.0, -4.0, E)))
                rock_n = 0.45 * _noise2(f"{key}|rock", 8.0) * (1.0 - _smooth(-65.0, 0.0, E))
                if is_shack_lm:
                    sh_fade = _smooth(18.0, 36.0, np.hypot(U, V))
                    h_prom = h_prom * sh_fade
                    rock_n = rock_n * sh_fade
                land_m = E < 0
                out[land_m] += (h_prom + rock_n)[land_m]
                notes["talus"] = (E <= 0) & (E >= -12.0)
            elif form == "shingle_spit":
                # Narrow raised shingle ridge 6-10 m wide, 1-2 m high along the shore, with a shallow lagoon behind
                w_spit = 6.0 + 4.0 * _unit(f"{key}|spit|w")
                h_spit = 1.0 + 1.0 * _unit(f"{key}|spit|h")
                e_spit = -wb_ * 0.65 - w_spit * 0.5
                ridge = h_spit * np.exp(-((E - e_spit) / (w_spit * 0.5)) ** 2)
                out += ridge
                r_lt = 22.0 + 14.0 * _unit(f"{key}|lag|rt")
                r_ls = 8.0 + 5.0 * _unit(f"{key}|lag|rs")
                side_l = 1.0 if _unit(f"{key}|lag|side") >= 0.5 else -1.0
                base_tl = max(44.0 + 20.0 * _unit(f"{key}|lag|t"), r_lt + clear_r + 12.0)
                keep_pts = notes.get("keep", ())
                best_lag = None
                for cand_t in (side_l * base_tl, -side_l * base_tl, side_l * (base_tl + 48.0), -side_l * (base_tl + 48.0),
                               side_l * (base_tl + 96.0), -side_l * (base_tl + 96.0)):
                    el_c = float(np.interp(cand_t, tl, el))
                    s_c = el_c - wb_ - w_spit - r_ls - 5.0
                    u_c, v_c = s_c * nx - cand_t * nz, s_c * nz + cand_t * nx
                    clr = min((math.hypot(u_c - ku, v_c - kv) - (max(r_lt, r_ls) + kr) for ku, kv, kr in keep_pts),
                              default=100.0)
                    if best_lag is None or clr > best_lag[0]:
                        best_lag = (clr, cand_t, s_c, u_c, v_c)
                    if clr >= 4.0:
                        break
                _, t_lag, s_lag, lag_u, lag_v = best_lag
                lag_lvl = sl + 0.35 + 0.25 * _unit(f"{key}|lag|lvl")
                lag_dep = 0.8 + 0.4 * _unit(f"{key}|lag|dep")
                d_lag = np.hypot((S - s_lag) / r_ls, (T - t_lag) / r_lt)
                in_lag = d_lag < 1.0
                out[in_lag] = np.minimum(out[in_lag], (lag_lvl - lag_dep * (1.0 - d_lag ** 2))[in_lag])
                rim_lag = (d_lag >= 1.0) & (d_lag < 1.35)
                out[rim_lag] = np.minimum(
                    out[rim_lag],
                    (lag_lvl + 0.08 + (out - lag_lvl - 0.08) * _smooth(1.0, 1.35, d_lag))[rim_lag],
                )
                lag_poly = []
                for a_i in range(20):
                    th_a = 2.0 * math.pi * a_i / 20
                    ss = s_lag + r_ls * (0.94 + 0.06 * _unit(f"{key}|lagp|{a_i}")) * math.cos(th_a)
                    tt = t_lag + r_lt * (0.94 + 0.06 * _unit(f"{key}|lagt|{a_i}")) * math.sin(th_a)
                    lag_poly.append((ss * nx - tt * nz, ss * nz + tt * nx))
                notes.setdefault("lagoons", []).append({
                    "kind": "lake", "level": lag_lvl, "poly": lag_poly,
                    "c": (lag_u, lag_v), "r": max(r_lt, r_ls) + 3.0,
                })
            elif form == "salt_marsh":
                # Very low land 0-1.5 m above the sea, with 2-4 winding creeks that share one width family and
                # taper consistently from a narrow landward head (1.5-2.5 m) to the mouth (4-7 m).
                from scipy.spatial import cKDTree
                marsh_y = sl + 0.25 + 1.10 * (1.0 / (1.0 + np.exp(-(h - top_ref) / 3.5)))
                inland_m = E < -wb_
                tb_m = _smooth(-wb_, -wb_ - wd, E)
                out[inland_m] = (y_top + (marsh_y - y_top) * tb_m)[inland_m]
                n_creeks = 2 + int(_unit(f"{key}|creeks|n") * 3)
                w_head_c = round(1.65 + 0.65 * _unit(f"{key}|creeks|w_head"), 2)
                w_mouth_c = round(4.35 + 2.25 * _unit(f"{key}|creeks|w_mouth"), 2)
                min_t = max(36.0, clear_r + 18.0)
                slots = [-135.0, 55.0, -60.0, 130.0]
                cells_uv = np.stack([U.ravel(), V.ravel()], axis=1)
                for k_cr in range(n_creeks):
                    base_t = slots[k_cr] + (-10.0 + 20.0 * _unit(f"{key}|creek|{k_cr}|t"))
                    if abs(base_t) < min_t:
                        base_t = math.copysign(min_t + 8.0 * k_cr, base_t if base_t != 0 else 1.0)
                    s_rel = np.arange(-220.0, 2.0, 2.0)
                    amp_c = 5.0 + 4.0 * _unit(f"{key}|creek|{k_cr}|amp")
                    wob_c = amp_c * _noise1(f"{key}|creek|{k_cr}", 45.0, s_rel)
                    fade_c = _smooth(min_t, min_t + 25.0, np.hypot(s_rel, base_t))
                    t_pts = base_t + wob_c * fade_c
                    el_pts = np.interp(t_pts, tl, el)
                    s_pts = el_pts + s_rel
                    cu_pts = s_pts * nx - t_pts * nz
                    cv_pts = s_pts * nz + t_pts * nx
                    u_tap = (s_rel - s_rel[0]) / max(1.0, float(s_rel[-1] - s_rel[0]))
                    cw_pts = w_head_c + (w_mouth_c - w_head_c) * u_tap
                    chw_pts = cw_pts * 0.5
                    tree_c = cKDTree(np.column_stack([cu_pts, cv_pts]))
                    d_c, idx_c = tree_c.query(cells_uv, k=1, distance_upper_bound=12.0)
                    D_c = d_c.reshape(SIDE, SIDE)
                    idx_grid = np.where(np.isfinite(D_c), idx_c.reshape(SIDE, SIDE), 0)
                    chw_cell = chw_pts[np.clip(idx_grid, 0, len(chw_pts) - 1)]
                    c_lvl = sl + 0.12
                    ch_c = (D_c < chw_cell) & (E <= 0)
                    out[ch_c] = np.minimum(
                        out[ch_c],
                        (c_lvl - 0.65 * np.clip(1.0 - (D_c / chw_cell) ** 2, 0.0, 1.0))[ch_c],
                    )
                    bk_c = (D_c >= chw_cell) & (D_c < chw_cell + 2.0) & (E <= 0)
                    out[bk_c] = np.minimum(
                        out[bk_c],
                        (c_lvl + (out - c_lvl) * _smooth(chw_cell, chw_cell + 2.0, D_c))[bk_c],
                    )
                    n_seg = 4
                    n_pts = len(cu_pts)
                    for s_idx in range(n_seg):
                        i0 = (s_idx * (n_pts - 1)) // n_seg
                        i1 = ((s_idx + 1) * (n_pts - 1)) // n_seg
                        seg_u, seg_v = cu_pts[i0:i1 + 1], cv_pts[i0:i1 + 1]
                        seg_line = [(float(a), float(b)) for a, b in zip(seg_u[::2], seg_v[::2])]
                        end_pt = (float(seg_u[-1]), float(seg_v[-1]))
                        if seg_line[-1] != end_pt:
                            seg_line.append(end_pt)
                        seg_w = round(w_head_c + (w_mouth_c - w_head_c) * (s_idx / (n_seg - 1)), 2)
                        seg_hw = seg_w * 0.5
                        D_seg = np.where((idx_grid >= i0) & (idx_grid <= i1), D_c, np.inf)
                        notes.setdefault("creeks", []).append({
                            "level": c_lvl, "line": seg_line, "width": seg_w,
                            "flow": (nx, nz), "D": D_seg, "hw": seg_hw,
                        })
        elif f["biome"] == "Beach" and form == "stream_mouth":
            # A stream crossing the sand to the sea, tapering from 1.5-2.5 m at its head to 4-7 m at its mouth
            from scipy.spatial import cKDTree
            side_s = 1.0 if _unit(f"{key}|stream|side") >= 0.5 else -1.0
            min_t = max(36.0, clear_r + 18.0)
            base_t = side_s * (min_t + 16.0 * _unit(f"{key}|stream|t"))
            s_rel = np.arange(-240.0, 4.0, 2.0)
            amp_s = 6.0 + 4.0 * _unit(f"{key}|stream|amp")
            wob_s = amp_s * _noise1(f"{key}|stream", 55.0, s_rel)
            fade_s = _smooth(min_t, min_t + 25.0, np.hypot(s_rel, base_t))
            t_pts = base_t + wob_s * fade_s
            el_pts = np.interp(t_pts, tl, el)
            s_pts = el_pts + s_rel
            cu_pts = s_pts * nx - t_pts * nz
            cv_pts = s_pts * nz + t_pts * nx
            w_head_s = round(1.65 + 0.65 * _unit(f"{key}|stream|w_head"), 2)
            w_mouth_s = round(4.35 + 2.25 * _unit(f"{key}|stream|w_mouth"), 2)
            u_tap = (s_rel - s_rel[0]) / max(1.0, float(s_rel[-1] - s_rel[0]))
            sw_pts = w_head_s + (w_mouth_s - w_head_s) * u_tap
            shw_pts = sw_pts * 0.5
            cells_uv = np.stack([U.ravel(), V.ravel()], axis=1)
            tree_s = cKDTree(np.column_stack([cu_pts, cv_pts]))
            d_s, idx_s = tree_s.query(cells_uv, k=1, distance_upper_bound=12.0)
            D_s = d_s.reshape(SIDE, SIDE)
            if np.isfinite(D_s).any():
                idx_grid = np.where(np.isfinite(D_s), idx_s.reshape(SIDE, SIDE), 0)
                shw_cell = shw_pts[np.clip(idx_grid, 0, len(shw_pts) - 1)]
                s_lvl = sl + 0.25
                ch_s = (D_s < shw_cell) & (E <= 2.0)
                out[ch_s] = np.minimum(
                    out[ch_s],
                    (s_lvl - 0.75 * np.clip(1.0 - (D_s / shw_cell) ** 2, 0.0, 1.0))[ch_s],
                )
                bk_s = (D_s >= shw_cell) & (D_s < shw_cell + 3.0) & (E <= 2.0)
                out[bk_s] = np.minimum(
                    out[bk_s],
                    (s_lvl + 0.1 + (out - s_lvl - 0.1) * _smooth(shw_cell, shw_cell + 3.0, D_s))[bk_s],
                )
                n_seg = 4
                n_pts = len(cu_pts)
                for s_idx in range(n_seg):
                    i0 = (s_idx * (n_pts - 1)) // n_seg
                    i1 = ((s_idx + 1) * (n_pts - 1)) // n_seg
                    seg_u, seg_v = cu_pts[i0:i1 + 1], cv_pts[i0:i1 + 1]
                    seg_line = [(float(a), float(b)) for a, b in zip(seg_u[::2], seg_v[::2])]
                    end_pt = (float(seg_u[-1]), float(seg_v[-1]))
                    if seg_line[-1] != end_pt:
                        seg_line.append(end_pt)
                    seg_w = round(w_head_s + (w_mouth_s - w_head_s) * (s_idx / (n_seg - 1)), 2)
                    seg_hw = seg_w * 0.5
                    D_seg = np.where((idx_grid >= i0) & (idx_grid <= i1), D_s, np.inf)
                    notes.setdefault("creeks", []).append({
                        "level": s_lvl, "line": seg_line, "width": seg_w,
                        "flow": (nx, nz), "D": D_seg, "hw": seg_hw,
                    })
        wl = el
        if kind == "beach" or form == "bay":
            notes["beach"] = (E <= 0) & (E >= -wb_)
            notes["beach_w"] = wb_
            notes["beach_slope"] = sb
    # the sea's polygon: the waterline across, closed far out on the sea side, clipped to the map
    wu, wv = wl * nx - tl * nz, wl * nz + tl * nx
    far = 2000.0
    ring = list(zip(wu.tolist(), wv.tolist()))
    ring += [(float(wu[-1] + nx * far), float(wv[-1] + nz * far)), (float(wu[0] + nx * far), float(wv[0] + nz * far))]
    poly = Polygon(ring).buffer(0).intersection(box(-HALF_MAP, -HALF_MAP, HALF_MAP, HALF_MAP))
    polys = [p for p in getattr(poly, "geoms", [poly]) if not p.is_empty and p.geom_type == "Polygon"]
    notes["sea_poly"] = [[(float(x), float(z)) for x, z in p.exterior.coords] for p in polys]
    notes["sea_level"] = float(sl)
    notes["E"] = E
    notes["coast_dir"] = (nx, nz)
    notes["wl"] = wl
    notes["tl"] = tl
    return out


def _river(f, h, U, V, notes):
    from scipy.ndimage import distance_transform_edt
    r = f["river"]
    key = f["key"]
    form = f.get("form") if f["biome"] == "Riverbank" else None
    clear_r = float(f["site"]["clear_r"]) if f.get("site") else 0.0
    nx, nz = _dir(r["bearing"])
    ax_, az_ = -nz, nx                              # along the river
    fx, fz = _dir(r["flow"])
    if ax_ * fx + az_ * fz < 0:
        ax_, az_ = -ax_, -az_
    t = np.arange(-460.0, 460.01, 0.7)
    amp = 14.0 + 14.0 * _unit(f"{key}|meander")
    m1 = amp * _noise1(f"{key}|meander", 220.0, t)
    m1 -= amp * _noise1(f"{key}|meander", 220.0, [0.0])[0] * np.exp(-(t / 90.0) ** 2)
    amp2 = 4.5 + 4.5 * _unit(f"{key}|meander2")
    m2 = amp2 * _noise1(f"{key}|meander2", 95.0, t) * (1.0 - np.exp(-(t / 65.0) ** 2))
    m = m1 + m2
    if not f.get("point_scene") and f.get("kind") in ("Ferry Crossing", "Fishing Shack"):
        r_dist = float(r["dist"])
    else:
        r_dist = max(r["dist"], clear_r + r["width"] * 0.5 + 16.0)
    bank_mill = f.get("bank_mill")
    if bank_mill:
        # THE RIVER LAID ALONG THE MILL'S WHEEL (see facts): the river runs straight past the wheel (the meander
        # is damped to nothing about its station, flat to the second order: within +-30 m the bend is under 1.5 m, so
        # the wheel's plane runs along the current and the mill does not sit on a bend), and its centre line stands
        # so that the wheel hangs over the channel -- the wall's face on the water's edge, the wheel's centre half its
        # width inside it. The wheel's plane is the along-river direction by construction: the host step turned the
        # building to the river's bearing.
        wu_m, wv_m = bank_mill["wheel"]
        s_wheel = wu_m * nx + wv_m * nz
        t_wheel = wu_m * ax_ + wv_m * az_
        m = m * (1.0 - np.exp(-((t - t_wheel) / 110.0) ** 2))
        r_dist = s_wheel + (r["width"] * 0.5 + 0.02 - bank_mill["w"] * 0.5)
    lu = nx * (r_dist + m) + ax_ * t
    lv = nz * (r_dist + m) + az_ * t
    j = np.round(lu + HALF_MAP).astype(int)
    i = np.round(lv + HALF_MAP).astype(int)
    ok = (i >= 0) & (i < SIDE) & (j >= 0) & (j < SIDE)
    mask = np.ones((SIDE, SIDE), dtype=bool)
    mask[i[ok], j[ok]] = False
    D = distance_transform_edt(mask) * CELL
    hw = r["width"] / 2.0
    r_width_out = float(r["width"])
    out = h.copy()
    if form == "gorge":
        # The river runs in a cut 6-15 m deep with steep banks
        gorge_cut = 6.0 + 9.0 * _unit(f"{key}|gorge|cut")
        top_rim = float(np.percentile(h[i[ok], j[ok]], 50)) if ok.any() else 0.0
        level = top_rim - gorge_cut
        depth = 1.4 + 1.2 * _unit(f"{key}|rdepth")
        bank = 4.5 + 2.5 * _unit(f"{key}|rbank")
        fp = 14.0 + 8.0 * _unit(f"{key}|rfp")
        top = top_rim
        fpz = (D >= hw + bank) & (D < hw + bank + fp)
        tb = _smooth(hw + bank, hw + bank + fp, D)
        out[fpz] = (top + (h - top) * tb)[fpz]
        bk = (D >= hw) & (D < hw + bank)
        out[bk] = (level - 0.2 + (top - level + 0.2) * _smooth(hw, hw + bank, D))[bk]
        ch = D < hw
        out[ch] = (level - depth * np.clip(1.0 - (D / hw) ** 2, 0.0, 1.0) ** 0.7)[ch]
    elif form == "braided":
        # A wide gravel bed with 2-3 channels sharing one width family; shelf rocks as gravel bars between channels
        level = float(np.percentile(h[i[ok], j[ok]], 15)) - 1.2 if ok.any() else -1.5
        # (R8) a braid's channels stay channels: a river-rule river wider than 30 m splits into 30 m threads
        # (every older record's width is 30 m or less, so it reads as it did)
        w_fam = max(14.0, min(30.0, round(float(r["width"]), 2)))
        n_ch = 2 + int(_unit(f"{key}|braid|n") * 2)
        ch_widths = [round(max(14.0, w_fam * (1.0 - 0.04 * k)), 2) for k in range(n_ch)]
        # (PLAN_CT2 R8 follow-up; user 11-19: "braided river, single channel with islands") a river-rule braid is ONE
        # wide channel winding like the main river, with gravel bars (islands) standing in it; an older record keeps
        # its parallel threads exactly
        braid2 = int(f.get("river_rule") or 0) >= 2
        osc2 = None
        if braid2:
            n_ch = 1
            w_isl = round(min(58.0, max(40.0, w_fam * 1.9)), 2)      # the braid's water in one channel (>= 14: probe M14)
            ch_widths = [w_isl]
            bed_hw = w_isl * 0.5 + 8.0
            offsets = [0.0]
            bar_centers = [0.0]
            # the channel's own line: a gentle wander, its water kept off the site at (0, 0) (pushed out about it, soft)
            osc2 = (w_fam * 0.10) * np.sin(t / 58.0 + 2.0 * math.pi * _unit(f"{key}|braid|0|ph"))
            osc2 = osc2 + np.exp(-(t / (clear_r + 45.0)) ** 2) * np.maximum(0.0, (clear_r + 16.0 + 0.5 * w_isl) - (r_dist + m) - osc2)
            jj2 = np.round(nx * (r_dist + m + osc2) + ax_ * t + HALF_MAP).astype(int)
            ii2 = np.round(nz * (r_dist + m + osc2) + az_ * t + HALF_MAP).astype(int)
            ok2 = (ii2 >= 0) & (ii2 < SIDE) & (jj2 >= 0) & (jj2 < SIDE)
            mask2 = np.ones((SIDE, SIDE), dtype=bool)
            mask2[ii2[ok2], jj2[ok2]] = False
            D = distance_transform_edt(mask2) * CELL      # the banks, the router, stands, rocks and pads all see this channel
        elif n_ch == 2:
            bed_hw = max(28.0, w_fam * 1.65)
            offsets = [-bed_hw * 0.48, bed_hw * 0.48]
            bar_centers = [0.0]
        else:
            bed_hw = max(44.0, w_fam * 2.55)
            offsets = [-bed_hw * 0.62, 0.0, bed_hw * 0.62]
            bar_centers = [-bed_hw * 0.31, bed_hw * 0.31]
        bank = 3.0 + 1.5 * _unit(f"{key}|rbank")
        fp = 35.0 + 25.0 * _unit(f"{key}|rfp")
        top = level + 0.9
        fpz = (D >= bed_hw + bank) & (D < bed_hw + bank + fp)
        tb = _smooth(bed_hw + bank, bed_hw + bank + fp, D)
        out[fpz] = (top + (h - top) * tb)[fpz]
        bk = (D >= bed_hw) & (D < bed_hw + bank)
        out[bk] = (level + 0.25 + (top - level - 0.25) * _smooth(bed_hw, bed_hw + bank, D))[bk]
        bed = D < bed_hw
        out[bed] = level + 0.22 + 0.12 * _noise2(f"{key}|gravel", 10.0)[bed]
        D_min = np.full((SIDE, SIDE), np.inf)
        braid_extra = []
        osc_k = []
        for k_ch in range(n_ch):
            if braid2:
                osc = osc2
            else:
                ph = 2.0 * math.pi * _unit(f"{key}|braid|{k_ch}|ph")
                osc = (w_fam * 0.10) * np.sin(t / (48.0 + 12.0 * k_ch) + ph) + offsets[k_ch]
            osc_k.append(osc)
            cu_k = nx * (r_dist + m + osc) + ax_ * t
            cv_k = nz * (r_dist + m + osc) + az_ * t
            jj_k = np.round(cu_k + HALF_MAP).astype(int)
            ii_k = np.round(cv_k + HALF_MAP).astype(int)
            ok_k = (ii_k >= 0) & (ii_k < SIDE) & (jj_k >= 0) & (jj_k < SIDE)
            mask_k = np.ones((SIDE, SIDE), dtype=bool)
            mask_k[ii_k[ok_k], jj_k[ok_k]] = False
            D_k = distance_transform_edt(mask_k) * CELL
            chw = ch_widths[k_ch] * 0.5
            D_min = np.minimum(D_min, D_k - chw)
            ch_m = D_k < chw
            out[ch_m] = np.minimum(out[ch_m], (level - 1.1 * np.clip(1.0 - (D_k / chw) ** 2, 0.0, 1.0) ** 0.7)[ch_m])
            line_k = [(float(a), float(b)) for a, b in zip(cu_k[::6], cv_k[::6])]
            if k_ch == 0:
                lu, lv = cu_k, cv_k
                hw = chw
                r_width_out = ch_widths[0]
            else:
                braid_extra.append({
                    "level": level, "line": line_k, "width": ch_widths[k_ch],
                    "flow": (ax_, az_), "D": D_k, "hw": chw,
                })
        notes["braid_channels"] = braid_extra
        if braid2:
            notes["braid_islands"] = _braid_islands(out, U, V, key, level, w_isl, t, m, osc2, r_dist, (nx, nz), (ax_, az_))
        # Candidate spots for gravel-bar shelf rocks between the braided channels
        bars = []
        # (review B2) a river-rule braid's gravel bars are its served islands, not these between-channel rocks
        for k_b in range(0 if braid2 else 18):
            tb_pos = -180.0 + 360.0 * _unit(f"{key}|bbar|{k_b}|t")
            sb_off = (-0.55 + 1.10 * _unit(f"{key}|bbar|{k_b}|s")) * (bed_hw * 0.65)
            m_at = float(np.interp(tb_pos, t, m))
            bu = nx * (r_dist + m_at + sb_off) + ax_ * tb_pos
            bv = nz * (r_dist + m_at + sb_off) + az_ * tb_pos
            bi, bj = int(round(bv + HALF_MAP)), int(round(bu + HALF_MAP))
            if not (0 <= bi < SIDE and 0 <= bj < SIDE and D_min[bi, bj] > 0.5):
                sb_off = bar_centers[k_b % len(bar_centers)]
                bu = nx * (r_dist + m_at + sb_off) + ax_ * tb_pos
                bv = nz * (r_dist + m_at + sb_off) + az_ * tb_pos
                bi, bj = int(round(bv + HALF_MAP)), int(round(bu + HALF_MAP))
            if 0 <= bi < SIDE and 0 <= bj < SIDE and D_min[bi, bj] > 0.5:
                bars.append((float(bu), float(bv)))
        notes["braid_bars"] = bars
    else:
        level = float(np.percentile(h[i[ok], j[ok]], 15)) - 1.2 if ok.any() else -1.5
        depth = 1.2 + 1.3 * _unit(f"{key}|rdepth")
        bank = 2.8 + 1.4 * _unit(f"{key}|rbank")
        bench_w = 14.0 + 10.0 * _unit(f"{key}|rbench_w")
        bench_h = 0.85 + 0.25 * _unit(f"{key}|rbench_h")
        fp = 32.0 + 24.0 * _unit(f"{key}|rfp")
        bench_y = level + bench_h + 0.08 * _noise2(f"{key}|fp_n", 28.0)

        # Bend curvature: outside of a bend gets a steep cut bank (1-2.5 m), inside gets a low slip-off
        # slope with a gravel margin, leading onto a floodplain bench.
        T_r = U * ax_ + V * az_
        S_r = U * nx + V * nz
        m_at_grid = np.interp(T_r, t, m)
        side_sign = np.where(S_r >= r_dist + m_at_grid, 1.0, -1.0)
        d2m = np.gradient(np.gradient(m, 0.7), 0.7)
        scale_d2 = max(1e-4, float(np.percentile(np.abs(d2m), 78)))
        curv_at = np.interp(T_r, t, np.clip(-d2m / scale_d2, -1.0, 1.0))
        bend_out = side_sign * curv_at
        if not f.get("point_scene") and f.get("kind") in ("Ferry Crossing", "Fishing Shack"):
            bend_out = bend_out * _smooth(16.0, 32.0, np.hypot(U, V))
        cut_w = np.clip(bend_out, 0.0, 1.0)
        slip_w = np.clip(-bend_out, 0.0, 1.0)
        str_w = np.clip(1.0 - cut_w - slip_w, 0.0, 1.0)

        w_cut = 1.8 + 0.6 * _unit(f"{key}|rcut_w")
        cut_h = 1.40 + 0.95 * _unit(f"{key}|rcut_h")
        y_cut = np.where(
            D < hw + w_cut,
            level + 0.08 + (cut_h - 0.08) * _smooth(hw, hw + w_cut, D),
            level + cut_h + (bench_y - (level + cut_h)) * _smooth(hw + w_cut, hw + 13.0, D),
        )
        grav_y = level + 0.08 + 0.20 * _smooth(hw, hw + 4.5, D) + 0.03 * _noise2(f"{key}|grav", 7.0)
        y_slip = np.where(
            D < hw + 4.5,
            grav_y,
            grav_y + (bench_y - grav_y) * _smooth(hw + 4.5, hw + 14.0, D),
        )
        y_str = level + 0.08 + (bench_y - (level + 0.08)) * _smooth(hw, hw + bank, D)

        bk = (D >= hw) & (D < hw + 14.0)
        out[bk] = (cut_w * y_cut + slip_w * y_slip + str_w * y_str)[bk]
        bench_z = (D >= hw + 14.0) & (D < hw + 14.0 + bench_w)
        out[bench_z] = (bench_y + 0.15 * (h - bench_y) * _smooth(hw + 14.0, hw + 14.0 + bench_w, D))[bench_z]
        fpz = (D >= hw + 14.0 + bench_w) & (D < hw + 14.0 + bench_w + fp)
        tb = _smooth(hw + 14.0 + bench_w, hw + 14.0 + bench_w + fp, D)
        bench_edge_y = bench_y + 0.15 * (h - bench_y)
        out[fpz] = (bench_edge_y + (h - bench_edge_y) * tb)[fpz]
        ch = D < hw
        out[ch] = (level - depth * np.clip(1.0 - (D / hw) ** 2, 0.0, 1.0) ** 0.7)[ch]
        if form == "meander":
            # An oxbow: a crescent "lake" pool 30-60 m long beside the river
            ox_len = 30.0 + 30.0 * _unit(f"{key}|oxbow|len")
            r_ox = ox_len * 0.45
            w_ox = 4.2 + 2.2 * _unit(f"{key}|oxbow|w")
            side_ox = 1.0 if _unit(f"{key}|oxbow|side") >= 0.5 else -1.0
            base_tox = max(58.0 + 35.0 * _unit(f"{key}|oxbow|t"), r_ox + clear_r + 16.0)
            keep_pts = notes.get("keep", ())
            best_ox = None
            for cand_t in (side_ox * base_tox, -side_ox * base_tox, side_ox * (base_tox + 55.0),
                           -side_ox * (base_tox + 55.0), side_ox * (base_tox + 110.0), -side_ox * (base_tox + 110.0)):
                m_c = float(np.interp(cand_t, t, m))
                s_c = r_dist + m_c + hw + 14.0 + r_ox
                u_c, v_c = nx * s_c + ax_ * cand_t, nz * s_c + az_ * cand_t
                clr = min((math.hypot(u_c - ku, v_c - kv) - (r_ox + w_ox + kr) for ku, kv, kr in keep_pts),
                          default=100.0)
                if best_ox is None or clr > best_ox[0]:
                    best_ox = (clr, cand_t, s_c, u_c, v_c)
                if clr >= 4.0:
                    break
            _, t_ox, s_ox, ox_u, ox_v = best_ox
            ox_lvl = level + 0.15
            # Crescent arc opening toward the river (-nx, -nz)
            angles = np.linspace(-0.72 * math.pi, 0.72 * math.pi, 14)
            outer_pts, inner_pts = [], []
            arc_c = []
            for ang_o in angles:
                ca, sa = math.cos(ang_o), math.sin(ang_o)
                cu_a = ox_u + (nx * ca + ax_ * sa) * r_ox
                cv_a = ox_v + (nz * ca + az_ * sa) * r_ox
                arc_c.append((cu_a, cv_a))
                taper = math.sin(max(0.15, (ang_o / (0.72 * math.pi) + 1.0) * 0.5 * math.pi))
                hw_a = w_ox * taper
                outer_pts.append((cu_a + (nx * ca + ax_ * sa) * hw_a, cv_a + (nz * ca + az_ * sa) * hw_a))
                inner_pts.append((cu_a - (nx * ca + ax_ * sa) * hw_a, cv_a - (nz * ca + az_ * sa) * hw_a))
            ox_poly = outer_pts + list(reversed(inner_pts))
            D_ox = np.full((SIDE, SIDE), np.inf)
            for cu_a, cv_a in arc_c:
                D_ox = np.minimum(D_ox, np.hypot(U - cu_a, V - cv_a))
            in_ox = D_ox < w_ox
            out[in_ox] = np.minimum(out[in_ox], (ox_lvl - 0.95 * (1.0 - (D_ox / w_ox) ** 2))[in_ox])
            rim_ox = (D_ox >= w_ox) & (D_ox < w_ox + 3.5)
            out[rim_ox] = np.minimum(
                out[rim_ox],
                (ox_lvl + 0.08 + (out - ox_lvl - 0.08) * _smooth(w_ox, w_ox + 3.5, D_ox))[rim_ox],
            )
            notes.setdefault("lagoons", []).append({
                "kind": "lake", "level": ox_lvl, "poly": ox_poly,
                "c": (ox_u, ox_v), "r": r_ox + w_ox + 3.0,
            })
    line = [(float(a), float(b)) for a, b in zip(lu[::6], lv[::6])]
    notes["river"] = {"level": level, "line": line, "width": r_width_out, "flow": (ax_, az_), "D": D, "hw": hw,
                      "r_dist": r_dist, "nx": nx, "nz": nz, "t": t, "m": m}
    return out


def _braid_islands(out, U, V, key, level, width, t, m, osc, r_dist, nrm, alo):
    """(user 11-19) The gravel bars standing in a river-rule braid's one channel: lens-shaped, long with the flow,
    blunt upstream and tapering down, sized and placed irregularly, each kept off the banks and off the channel's
    centre line. Their ground is raised into `out` (just over the water); each keeps what it replaced, so a bar a
    road crosses is taken out again (_drop_crossing_islands) once the roads are known."""
    import shapely
    from shapely.geometry import Polygon
    nx, nz = nrm
    ax_, az_ = alo
    noise = _noise2(f"{key}|isl_n", 6.0)
    wd_max = min(8.0, (width * 0.5 - 8.5) * 0.5)
    isl = []
    for k in range(3 + int(_unit(f"{key}|isl|n") * 4)):
        t0 = -230.0 + 460.0 * _unit(f"{key}|isl|{k}|t")
        ln = 22.0 + 52.0 * _unit(f"{key}|isl|{k}|l") ** 1.3
        wd = min(2.6 + (wd_max - 2.6) * _unit(f"{key}|isl|{k}|w"), ln / 3.2)
        lo, hi = wd + 2.5, width * 0.5 - 6.0 - wd
        s = (lo + (hi - lo) * _unit(f"{key}|isl|{k}|s")) * (1.0 if _unit(f"{key}|isl|{k}|side") < 0.5 else -1.0)
        if any(abs(t0 - o["t0"]) < 0.5 * (ln + o["ln"]) + 8.0 and abs(s - o["s"]) < wd + o["wd"] + 3.0 for o in isl):
            continue
        taus = np.linspace(-1.0, 1.0, 15)
        xi = t0 + taus * ln * 0.5
        half = wd * (1.0 - taus ** 2) ** 0.75 * (1.0 - 0.25 * taus)
        lat = r_dist + np.interp(xi, t, m) + np.interp(xi, t, osc) + s
        left = [(nx * (a + b) + ax_ * x, nz * (a + b) + az_ * x) for x, a, b in zip(xi, lat, half)]
        right = [(nx * (a - b) + ax_ * x, nz * (a - b) + az_ * x) for x, a, b in zip(xi, lat, half)]
        poly = Polygon(left + right[::-1]).buffer(0)
        if poly.is_empty or poly.geom_type != "Polygon":
            continue
        x0, y0, x1, y1 = poly.bounds
        if min(x0, y0) < -HALF_MAP + 6 or max(x1, y1) > HALF_MAP - 6:
            continue
        i0, i1 = int(y0 + HALF_MAP) - 3, int(y1 + HALF_MAP) + 4
        j0, j1 = int(x0 + HALF_MAP) - 3, int(x1 + HALF_MAP) + 4
        gu, gv = U[i0:i1, j0:j1], V[i0:i1, j0:j1]
        pts = shapely.points(gu.ravel(), gv.ravel())
        dist = shapely.distance(poly.boundary, pts).reshape(gu.shape)
        sd = np.where(shapely.contains_xy(poly, gu.ravel(), gv.ravel()).reshape(gu.shape), dist, -dist)
        top = 0.32 + 0.10 * noise[i0:i1, j0:j1]
        new = level - 0.5 + (top + 0.5) * _smooth(-2.0, 0.3, sd)      # dry at the outline: no wet stair on the rim
        win = out[i0:i1, j0:j1]
        raised = (sd > -2.0) & (new > win)
        base = win.copy()
        win[raised] = new[raised]
        isl.append({"t0": t0, "ln": ln, "wd": wd, "s": s, "poly": list(poly.exterior.coords)[:-1], "win": (i0, i1, j0, j1),
                    "base": base, "raised": raised, "c": (float(poly.centroid.x), float(poly.centroid.y))})
    return isl


def _drop_crossing_islands(h, notes, lines):
    """A bar a road would cross (or come within a bridge's reach of) is taken out again: the ground it replaced is
    put back, so the road's bridge or ford spans clear water in one go."""
    from shapely.geometry import LineString, Polygon
    keep = []
    ls = [LineString(r["pts"]) for r in lines if len(r["pts"]) >= 2]
    for b in notes.get("braid_islands", []):
        pg = Polygon(b["poly"])
        if any(pg.distance(l) < 14.0 for l in ls):
            i0, i1, j0, j1 = b["win"]
            h[i0:i1, j0:j1][b["raised"]] = b["base"][b["raised"]]
        else:
            keep.append(b)
    notes["braid_islands"] = keep


def _fen(f, h, U, V, notes, keep, ways=()):
    key = f["key"]
    is_witch = (not f.get("point_scene")) and f.get("kind") == "Swamp Witch's Hut"
    form = f.get("form") if f["biome"] == "Wetlands" else "fen"
    clear_r = float(f["site"]["clear_r"]) if f.get("site") else 0.0
    min_c = max(28.0, clear_r + 20.0 if clear_r > 0.0 else 28.0)
    fb = f.get("fen_bearing")
    out = h.copy()
    road_keep = [(0.0, 0.0, min_c)] + list(keep)
    way_pts = []
    for w in ways:
        hw = float(w.get("w", PATH_W)) * 0.5 + 4.5
        for qx, qz in _densify(w["pts"], 2.0):
            way_pts.append((float(qx), float(qz)))
            road_keep.append((float(qx), float(qz), hw))

    def edge_to_way(cu, cv, pr):
        if not way_pts:
            return max(0.0, math.hypot(cu, cv) - pr * 0.92)
        return min(math.hypot(cu - wx, cv - wz) for wx, wz in way_pts) - pr * 0.92

    def fits(cu, cv, pr, pool_list, sep=4.0):
        if abs(cu) > HALF_MAP - pr - 8.0 or abs(cv) > HALF_MAP - pr - 8.0:
            return False
        if any(math.hypot(cu - ku, cv - kv) < pr + kr for ku, kv, kr in road_keep):
            return False
        if any(math.hypot(cu - q[0], cv - q[1]) < pr + q[2] + sep for q in pool_list):
            return False
        return True

    pools = []
    if is_witch and f.get("landmark"):
        ddx, ddz = f["landmark"]["door_dir"]
        pr_w = round(10.5 + 2.5 * _unit(f"{key}|witch_pool|r"), 2)
        # Keep the pool edge clear of the jetty foot (3.5 m from centre) by > 1.5 m so the 1 m grid
        # never interpolates the foot below water level, while the outer end (12-15.5 m) stays deep in it.
        s_w = 5.4 + pr_w
        pools.append((float(ddx * s_w), float(ddz * s_w), pr_w))

    if is_witch and f["biome"] != "Wetlands":
        pass
    elif form == "mere":
        # One still mere 60-120 m across (radius 30-60 m), its reed margin, plus 1-2 companion pools
        mr_base = 30.0 + 30.0 * _unit(f"{key}|mere|r")
        base_ang = fb if fb is not None else (_unit(f"{key}|mere|a") * 360.0)
        best_pos = None
        for mr_scale in (1.0, 0.85, 0.7, 0.55):
            mr = max(26.0, mr_base * mr_scale)
            min_rc = mr + min_c
            for d_off in (6.0 + 18.0 * _unit(f"{key}|mere|d"), 4.0, 14.0, 26.0):
                rc_m = min_rc + d_off
                for step_a in range(36):
                    ang_m = (base_ang + step_a * 10.0) % 360.0
                    dx_m, dz_m = _dir(ang_m)
                    cu_m, cv_m = dx_m * rc_m, dz_m * rc_m
                    if abs(cu_m) > HALF_MAP - mr - 8.0 or abs(cv_m) > HALF_MAP - mr - 8.0:
                        continue
                    clearance = min(
                        (math.hypot(cu_m - ku, cv_m - kv) - (mr + kr) for ku, kv, kr in road_keep),
                        default=100.0,
                    )
                    wd = edge_to_way(cu_m, cv_m, mr)
                    score = (clearance >= 1.0 and wd <= 40.0, clearance >= 0.0, -max(0.0, wd - 40.0), clearance)
                    if best_pos is None or score > best_pos[0]:
                        best_pos = (score, cu_m, cv_m, mr)
                    if clearance >= 4.0 and wd <= 38.0:
                        break
                if best_pos is not None and best_pos[0][0] and best_pos[0][3] >= 4.0:
                    break
            if best_pos is not None and best_pos[0][0]:
                break
        _, cu_m, cv_m, mr = best_pos
        pools.append((cu_m, cv_m, mr))
        n_small = 1 + int(_unit(f"{key}|mere|small") * 2)  # 1 or 2 companion pools >= 10 m across
        for k in range(n_small * 12):
            if len(pools) >= 1 + n_small + (1 if is_witch else 0):
                break
            u1, u2, u3 = (_unit(f"{key}|mpool|{k}|{c}") for c in "abc")
            ang = (u1 * 360.0 + k * 37.0) % 360.0
            pr = 5.6 + 4.4 * u3
            rc = min_c + pr + 4.0 + 70.0 * u2
            dx, dz = _dir(ang)
            cu, cv = dx * rc, dz * rc
            if not fits(cu, cv, pr, pools, sep=6.0):
                continue
            pools.append((cu, cv, pr))
    elif form == "carr":
        # Fewer pools, 3-4 (>= 10 m across), and the stands denser with birch/dead
        n = 3 + int(_unit(f"{key}|carr|pools") * 2)
        for k in range(n * 12):
            if len(pools) >= n:
                break
            u1, u2, u3, u4 = (_unit(f"{key}|pool|{k}|{c}") for c in "abcd")
            ang = ((fb + (u1 * 2.0 - 1.0) * 70.0)
                   if (fb is not None and u4 < 0.6 and k < n * 2)
                   else ((u1 * 360.0 + k * 43.0) % 360.0))
            pr = 5.6 + 7.4 * u3
            lo_r = min_c + pr + 4.0
            rc = lo_r + max(10.0, 110.0 - pr - lo_r) * (u2 ** 0.75)
            dx, dz = _dir(ang)
            cu, cv = dx * rc, dz * rc
            if not fits(cu, cv, pr, pools, sep=4.0):
                continue
            pools.append((cu, cv, pr))
    else:
        # "fen": at least 5 open pools >= 10 m across (radius 5.6-15 m) within 120 m of the centre
        n = 7 + int(_unit(f"{key}|pools") * 6)
        for k in range(n * 14):
            if len(pools) >= n:
                break
            u1, u2, u3, u4 = (_unit(f"{key}|pool|{k}|{c}") for c in "abcd")
            if fb is not None and u4 < 0.6 and k < n * 2:
                ang = fb + (u1 * 2.0 - 1.0) * 75.0
            else:
                ang = (u1 * 360.0 + k * 47.0) % 360.0
            pr = 5.6 + 9.4 * u3
            lo_r = min_c + pr + 4.0
            hi_r = max(lo_r + 6.0, 114.0 - pr)
            rc = lo_r + (hi_r - lo_r) * (u2 ** 0.7)
            dx, dz = _dir(ang)
            cu, cv = dx * rc, dz * rc
            if not fits(cu, cv, pr, pools, sep=3.5):
                continue
            pools.append((cu, cv, pr))

    # Every Wetlands form shows water from the road: >= 2 pools whose edge lies within 45 m of a road/path
    if f["biome"] == "Wetlands":
        near_way_pts = [(wx, wz) for wx, wz in way_pts if math.hypot(wx, wz) <= 92.0] or way_pts or [(0.0, 0.0)]
        min_total = 6 if form == "fen" else 2
        for attempt in range(96):
            near_cnt = sum(1 for cu, cv, pr in pools if edge_to_way(cu, cv, pr) <= 40.0)
            in_120 = sum(1 for cu, cv, _pr in pools if math.hypot(cu, cv) <= 114.0)
            if near_cnt >= 2 and (form != "fen" or in_120 >= min_total):
                break
            u1, u2, u3, u4 = (_unit(f"{key}|wpool|{attempt}|{c}") for c in "abcd")
            wx, wz = near_way_pts[int(u1 * len(near_way_pts)) % len(near_way_pts)]
            pr = 5.8 + 4.2 * u2
            off = pr + 8.5 + 24.0 * u3
            ang = (u4 * 360.0 + attempt * 53.0) % 360.0
            dx, dz = _dir(ang)
            cu, cv = wx + dx * off, wz + dz * off
            if math.hypot(cu, cv) > 112.0:
                continue
            if not fits(cu, cv, pr, pools, sep=3.5):
                continue
            if edge_to_way(cu, cv, pr) > 40.0:
                continue
            pools.append((cu, cv, pr))

    water = []
    for idx_p, (cu, cv, pr) in enumerate(pools):
        Dp = np.hypot(U - cu, V - cv)
        g0 = 0.0 if (is_witch and idx_p == 0) else float(_sample(out, cu, cv)[0])
        lvl = (-0.35 - _stilt_h(f)) if (is_witch and idx_p == 0) else (g0 - 0.20)
        dep = 0.85 + 0.65 * _unit(f"{key}|pd|{cu:.1f}")
        inner = Dp < pr
        out[inner] = np.minimum(out[inner], (lvl - dep * (1.0 - (Dp / pr) ** 2))[inner])
        rim = (Dp >= pr) & (Dp < pr + 4.0)
        out[rim] = np.minimum(out[rim], (lvl + 0.05 + (out - lvl - 0.05) * _smooth(pr, pr + 4.0, Dp))[rim])
        poly = []
        n_v = 24 if pr >= 25.0 else 18
        for a in range(n_v):
            th = 2.0 * math.pi * a / n_v
            rr = pr * (0.92 + 0.08 * _unit(f"{key}|pp|{cu:.1f}|{a}"))
            poly.append((cu + rr * math.cos(th), cv + rr * math.sin(th)))
        water.append({"kind": "fen", "level": lvl, "poly": poly, "c": (cu, cv), "r": pr})
    notes["pools"] = water
    return out


def _fill_deep_hollows(h, max_depth=4.5):
    """Clamp any closed hollow so no depression sits deeper than `max_depth` metres below its spill rim."""
    from scipy.ndimage import gaussian_filter, minimum_filter
    w_n = np.maximum.accumulate(h, axis=0)
    w_s = np.maximum.accumulate(h[::-1, :], axis=0)[::-1, :]
    w_w = np.maximum.accumulate(h, axis=1)
    w_e = np.maximum.accumulate(h[:, ::-1], axis=1)[:, ::-1]
    W = np.minimum(np.minimum(w_n, w_s), np.minimum(w_w, w_e))
    for _ in range(8):
        W[1:-1, 1:-1] = np.maximum(h[1:-1, 1:-1], minimum_filter(W, size=3, mode="nearest")[1:-1, 1:-1])
    floor = W - max_depth
    if np.any(h < floor):
        h = np.maximum(h, gaussian_filter(floor, sigma=1.5, mode="nearest"))
        h = np.maximum(h, W - max_depth)
    return h


def _mountain(f, h, U, V, notes):
    """Sculpt the three HIGH biomes:
      - Mountainside: steady 60-140 m rise toward the range, broad spurs and gullies (wavelength 120-250 m,
        amplitude 8-20 m) down the fall line, 1-3 broken crag bands (5-15 m tall) with convex scree aprons
        below, 1-3 m small-scale noise, and a level shoulder within 35 m of (0,0) eased out over 40 m.
      - Highland Pass: a saddle across the road's bearing with two flanks rising 50-110 m to either side,
        gentle descent both ways along the road from a col at (0,0), and a small tarn or cairn spot near the col.
      - Foothills: rolling hills of 15-35 m relief on a gentle tilt toward the range, a level shoulder at (0,0),
        and a 2-4 m wide beck in a gully when the facts have running water."""
    key = f["key"]
    biome = f["biome"]
    R = np.hypot(U, V)
    keep = notes.get("keep", [])

    if biome == "Mountainside":
        ux, uz = _dir(f["range_bearing"])
        tx, tz = -uz, ux
        S = U * ux + V * uz
        T = U * tx + V * tz
        # Total slope rise of 60-140 m across the 600 m map toward the range.
        rise = min(96.0, max(64.0, 64.0 + 0.40 * (float(f["amp"]) - 60.0)))
        g_up = rise / 540.0
        u_ease = _smooth(35.0, 75.0, R)
        r_out = np.maximum(0.0, R - 35.0) * (0.20 + 0.80 * u_ease)
        r_scale = np.where(R > 1e-6, (0.16 * np.minimum(R, 35.0) + r_out) / np.maximum(R, 1e-6), 0.16)
        S_eff = 305.0 * np.tanh((S * r_scale) / 305.0)
        h_slope = g_up * S_eff

        # Broad spurs and gullies running down the fall line (wavelength 120-250 m, amplitude 8-20 m).
        lam1 = 185.0 + 60.0 * _unit(f"{key}|mtn|lam1")
        lam2 = 122.0 + 44.0 * _unit(f"{key}|mtn|lam2")
        amp_sg = 8.5 + 8.5 * _unit(f"{key}|mtn|sg_amp")
        ph1 = _unit(f"{key}|mtn|ph1") * 2.0 * math.pi
        ph2 = _unit(f"{key}|mtn|ph2") * 2.0 * math.pi
        T_sg = T + 14.0 * _noise1(f"{key}|mtn|sg_wob", 220.0, S)
        spurs = amp_sg * (
            0.65 * np.sin(2.0 * math.pi * T_sg / lam1 + ph1)
            + 0.35 * np.cos(2.0 * math.pi * T_sg / lam2 + ph2)
        ) * _smooth(52.0, 135.0, R)

        # Crag bands (1-3 near-vertical steps 5-15 m tall along the contours, broken and discontinuous,
        # never across the centre) and convex scree fans below them.
        n_crags = 1 + (_seed(f"{key}|mtn|ncrags") % 3)
        face_mask = np.zeros(h.shape, dtype=bool)
        talus_mask = np.zeros(h.shape, dtype=bool)
        crag_total = np.zeros_like(h)
        scree_total = np.zeros_like(h)
        s_bases = (115.0, -135.0, 195.0)[:n_crags]
        for k, s_base in enumerate(s_bases):
            s0 = s_base + (14.0 if s_base > 0 else -14.0) * _unit(f"{key}|crag|{k}|s")
            s_c = s0 + 12.0 * _noise1(f"{key}|crag|{k}|wob", 170.0, T)
            h_c = 5.5 + 8.5 * _unit(f"{key}|crag|{k}|h")
            brk = (
                _noise1(f"{key}|crag|{k}|brk", 85.0, T)
                + 0.25 * np.sin(2.0 * math.pi * T / 135.0 + _unit(f"{key}|crag|{k}|bph") * 2.0 * math.pi)
            )
            mask_T = _smooth(0.05, 0.35, brk) * _smooth(68.0, 98.0, R)
            for ku, kv, kr in keep:
                mask_T = mask_T * _smooth(kr + 14.0, kr + 34.0, np.hypot(U - ku, V - kv))
            dS = S - s_c
            w_face = 4.5
            w_scree = 28.0 + 10.0 * _unit(f"{key}|crag|{k}|scree")
            step_u = _smooth(0.0, w_face, dS)
            crag_total += h_c * mask_T * step_u
            in_scree = (dS >= -w_scree) & (dS <= w_face)
            u_sc = np.clip((dS + w_scree) / w_scree, 0.0, 1.0) * (1.0 - step_u)
            scree_total += 0.22 * h_c * mask_T * np.sin(math.pi * (u_sc ** 0.8)) * in_scree
            face_mask |= (mask_T > 0.35) & (dS >= 0.0) & (dS <= w_face)
            talus_mask |= (mask_T > 0.25) & (dS >= -w_scree) & (dS < 0.0)
        notes["face"] = face_mask
        notes["talus"] = talus_mask

        # Small-scale noise only 1-3 m.
        amp_sm = 1.2 + 1.3 * _unit(f"{key}|mtn|sm")
        sm_noise = amp_sm * (0.65 * _noise2(f"{key}|mtn|n1", 44.0) + 0.35 * _noise2(f"{key}|mtn|n2", 16.0))
        out = h_slope + spurs + crag_total + scree_total + sm_noise
        out -= float(out[SIDE // 2, SIDE // 2])
        w_sh = 1.0 - _smooth(35.0, 75.0, R)
        h_sh = np.clip(out, -0.85, 0.85)
        out = out * (1.0 - w_sh) + h_sh * w_sh

    elif biome == "Highland Pass":
        rx, rz = _dir(f["pass_bearing"])
        fx, fz = -rz, rx
        S = U * rx + V * rz
        T = U * fx + V * fz
        flank_a = min(104.0, max(54.0, float(f["amp"]) * (0.92 + 0.14 * _unit(f"{key}|pass|fa"))))
        flank_b = min(104.0, max(54.0, float(f["amp"]) * (0.92 + 0.14 * _unit(f"{key}|pass|fb"))))
        k_open = min(abs(rx), abs(rz)) / max(abs(rx), abs(rz), 1e-6) + 0.08
        T_pos = np.maximum(0.0, T - k_open * np.abs(S))
        T_neg = np.maximum(0.0, -T - k_open * np.abs(S))
        T_eff = np.maximum(T_pos, T_neg)
        u_pos = _smooth(38.0, 265.0, T_pos) ** 1.35
        u_neg = _smooth(38.0, 265.0, T_neg) ** 1.35
        h_flanks = flank_a * u_pos + flank_b * u_neg
        drop_along = 9.0 + 9.0 * _unit(f"{key}|pass|drop")
        h_along = -drop_along * (_smooth(38.0, 290.0, np.abs(S)) ** 1.25)
        ribs = 2.2 * np.sin(2.0 * math.pi * S / 165.0 + _unit(f"{key}|pass|rph") * 2.0 * math.pi) * _smooth(85.0, 160.0, T_eff)
        sm_noise = 1.2 * (0.65 * _noise2(f"{key}|pass|n1", 45.0) + 0.35 * _noise2(f"{key}|pass|n2", 16.0))
        out = h_flanks + ribs + h_along + sm_noise
        out -= float(out[SIDE // 2, SIDE // 2])
        w_sh = 1.0 - _smooth(28.0, 82.0, R)
        h_sh = np.clip(0.15 * out, -0.75, 0.75)
        out = out * (1.0 - w_sh) + h_sh * w_sh
        notes["talus"] = T_eff > 110.0

        # A small tarn ("lake" water entry) or a cairn spot off the road near the col (keyed hash).
        has_tarn = _unit(f"{key}|pass|tarn_or_cairn") < 0.55
        tr = 8.5 + 3.5 * _unit(f"{key}|pass|tarn_r")
        spot = None
        for t_try in (46.0, -46.0, 54.0, -54.0, 62.0, -62.0):
            for s_try in (0.0, 16.0, -16.0, 28.0, -28.0):
                cu = s_try * rx + t_try * fx
                cv = s_try * rz + t_try * fz
                if math.hypot(cu, cv) < 38.0 + tr:
                    continue
                if any(math.hypot(cu - ku, cv - kv) < tr + kr + 3.0 for ku, kv, kr in keep):
                    continue
                spot = (cu, cv)
                break
            if spot is not None:
                break
        if spot is None:
            spot = (52.0 * fx, 52.0 * fz)
        cu, cv = spot
        if has_tarn:
            Dt = np.hypot(U - cu, V - cv)
            g0 = float(_sample(out, [cu], [cv])[0])
            lvl = g0 - 0.25
            dep = 1.1 + 0.5 * _unit(f"{key}|pass|tarn_d")
            w_t = 1.0 - _smooth(tr, tr + 6.0, Dt)
            tarn_bed = lvl - dep * (1.0 - _smooth(0.0, tr, Dt))
            out = out * (1.0 - w_t) + tarn_bed * w_t
            poly = []
            for a_i in range(18):
                th = 2.0 * math.pi * a_i / 18
                rr = tr * (0.92 + 0.08 * _unit(f"{key}|pass|tp|{a_i}"))
                poly.append((cu + rr * math.cos(th), cv + rr * math.sin(th)))
            notes.setdefault("lagoons", []).append(
                {"poly": poly, "level": lvl, "c": (cu, cv), "r": tr, "mask": Dt < tr + 2.0}
            )
        else:
            notes["pass_cairn"] = (cu, cv)

    else:
        # Foothills: rolling hills of 15-35 m relief on a gentle tilt toward the range, with a beck in a gully
        # when the facts have running water.
        out = h.copy()
        out -= float(out[SIDE // 2, SIDE // 2])
        w_sh = 1.0 - _smooth(35.0, 75.0, R)
        h_sh = np.clip(0.22 * out, -0.85, 0.85)
        out = out * (1.0 - w_sh) + h_sh * w_sh
        if f.get("beck") is not None:
            bk = f["beck"]
            nx, nz = _dir(bk["bearing"])
            tx, tz = -nz, nx
            S_bk = U * nx + V * nz
            T_bk = U * tx + V * tz
            d_bk = max(44.0, float(bk["dist"]))
            meander = (
                d_bk
                + 10.0 * _noise1(f"{key}|beck|m1", 140.0, T_bk)
                + 3.5 * _noise1(f"{key}|beck|m2", 50.0, T_bk)
            )
            D_bk = np.abs(S_bk - meander)
            bw = float(bk["width"])
            bhw = bw * 0.5
            gully_dep = 2.4 + 0.8 * _unit(f"{key}|beck|dep")
            w_gul = (1.0 - _smooth(bhw, bhw + 11.0, D_bk)) * _smooth(36.0, 48.0, R)
            bed_cut = gully_dep * (0.45 + 0.55 * (1.0 - _smooth(0.0, bhw + 2.5, D_bk)))
            out = out - bed_cut * w_gul
            tl = np.linspace(-HALF_MAP, HALF_MAP, 151)
            b_m = (
                d_bk
                + 10.0 * _noise1(f"{key}|beck|m1", 140.0, tl)
                + 3.5 * _noise1(f"{key}|beck|m2", 50.0, tl)
            )
            b_line = [(float(m * nx + t * tx), float(m * nz + t * tz)) for m, t in zip(b_m, tl)]
            b_samples = _sample(out, [p[0] for p in b_line], [p[1] for p in b_line])
            b_lvl = float(np.percentile(b_samples, 35)) - 0.15
            fx_b, fz_b = _dir(bk["flow"])
            notes.setdefault("creeks", []).append(
                {"line": b_line, "width": bw, "hw": bhw, "level": b_lvl, "flow": (fx_b, fz_b), "D": D_bk}
            )

    out = _fill_deep_hollows(out, max_depth=4.5)
    c_shift = float(out[SIDE // 2, SIDE // 2])
    if abs(c_shift) > 1e-9:
        out -= c_shift
        for lg in notes.get("lagoons", []):
            lg["level"] -= c_shift
        for cr in notes.get("creeks", []):
            cr["level"] -= c_shift
    w_inner = 1.0 - _smooth(35.0, 80.0, R)
    out = out * (1.0 - w_inner) + np.clip(out, -1.2, 1.2) * w_inner
    span = float(out.max() - out.min())
    if span > 190.0:
        scale = 188.0 / span
        w_out = _smooth(35.0, 75.0, R)
        out = out * (1.0 - w_out + w_out * scale)
    return out


def _pad(f, h, U, V, notes=None):
    """The host's pad: flat at y = 0 over its footprint and a margin, blended out over 12 m (for Smuggler's Cove,
    only a shingle apron in front of the cave mouth so the cliff stands behind it; for water landmarks, a tight
    margin that never fills in the adjacent water)."""
    import shapely
    from shapely.geometry import Point, Polygon
    lm = f["landmark"]
    cx, cz = f["center"]
    if lm:
        fp = Polygon([(x - cx, z - cz) for x, z in lm["footprint"]])
        if f.get("kind") == "Smuggler's Cove":
            pad_poly = Point(0.0, 0.0).buffer(2.0)
            flat, blend = 1.0, 2.5
        elif f.get("kind") in ("Ferry Crossing", "Fishing Shack", "Swamp Witch's Hut", "Bandit Hideout", "Watermill"):
            pad_poly = fp
            flat, blend = 1.0, 2.5
        else:
            pad_poly = fp
            flat, blend = 3.0, 12.0
    else:
        fp = Point(0.0, 0.0).buffer(3.0)
        pad_poly = fp
        flat, blend = 1.0, 8.0
    b = pad_poly.bounds
    pad = flat + blend + 1.0
    j0, j1 = int(b[0] - pad + HALF_MAP), int(b[2] + pad + HALF_MAP) + 1
    i0, i1 = int(b[1] - pad + HALF_MAP), int(b[3] + pad + HALF_MAP) + 1
    j0, i0 = max(0, j0), max(0, i0)
    j1, i1 = min(SIDE, j1), min(SIDE, i1)
    uu, vv = U[i0:i1, j0:j1], V[i0:i1, j0:j1]
    d = shapely.distance(pad_poly, shapely.points(uu.ravel(), vv.ravel())).reshape(uu.shape)
    w = 1.0 - _smooth(flat, flat + blend, d)
    if notes:
        if f.get("kind") == "Smuggler's Cove" and notes.get("coast_dir") is not None:
            nx, nz = notes["coast_dir"]
            s_loc = uu * nx + vv * nz
            w = np.where(s_loc < -2.6, 0.0, w)
        if "river" in notes:
            rv = notes["river"]
            # (a riverside watermill's wall stands on the water's edge: its pad reaches the edge)
            w = np.where(rv["D"][i0:i1, j0:j1] < rv["hw"] + (0.05 if f.get("bank_mill") else 0.5), 0.0, w)
        if "E" in notes and f.get("kind") != "Smuggler's Cove":
            w = np.where(notes["E"][i0:i1, j0:j1] > -0.5, 0.0, w)
        for p in notes.get("pools", []):
            dp = np.hypot(uu - p["c"][0], vv - p["c"][1])
            w = np.where(dp < p["r"] + 0.5, 0.0, w)
    # a stilt hut's ground is levelled stilts_h below its floor (y = 0); everything else's at y = 0
    y_pad = -_stilt_h(f)
    h[i0:i1, j0:j1] = h[i0:i1, j0:j1] * (1.0 - w) + y_pad * w
    return fp


def _stilt_h(f):
    """How far a stilt hut's floor stands above its ground (the box's stilts_h), else 0. THE FLOOR STAYS AT
    y = 0 - the rooms inside are drawn at the tier's storey 0, the pad - and the whole place (terrain and every
    water level) is set stilts_h lower instead (build's datum), so the stilts carry the floor without lifting
    the rooms (bench S1b: lifting the walls put the lord under the floor)."""
    lm = f.get("landmark")
    if not lm or f.get("kind") != "Swamp Witch's Hut":
        return 0.0
    return max((float(b.get("stilts_h") or 0.0) for b in lm["massing"] if b.get("shape") == "box"), default=0.0)


def _site_pad(f, h, U, V, notes=None):
    """A scene-kind landmark's level ground: levelled at the median ground height inside site['pad_r'] with a
    gentle residual tilt (at most 1 in 12) following the land, eased out over an 18 m skirt."""
    site = f.get("site")
    if site is None:
        return
    pad_r = float(site["pad_r"])
    skirt = 18.0
    reach = pad_r + skirt + 72.0
    j0, j1 = max(0, int(-reach + HALF_MAP)), min(SIDE, int(reach + HALF_MAP) + 1)
    i0, i1 = max(0, int(-reach + HALF_MAP)), min(SIDE, int(reach + HALF_MAP) + 1)
    uu, vv = U[i0:i1, j0:j1], V[i0:i1, j0:j1]
    hh = h[i0:i1, j0:j1]
    r = np.hypot(uu, vv)
    in_pad = r <= pad_r
    y0 = float(np.median(hh[in_pad])) if in_pad.any() else 0.0
    fit = r <= pad_r + skirt
    if int(fit.sum()) >= 3:
        A = np.stack([np.ones(int(fit.sum())), uu[fit], vv[fit]], axis=1)
        coef, *_ = np.linalg.lstsq(A, hh[fit], rcond=None)
        gx, gz = float(coef[1]) * 0.5, float(coef[2]) * 0.5
    else:
        gx, gz = 0.0, 0.0
    g_mag = math.hypot(gx, gz)
    max_g = min(1.0 / 12.0, 0.30 / max(pad_r, 1.0))
    if g_mag > max_g:
        gx *= max_g / g_mag
        gz *= max_g / g_mag
    pad_y = y0 + gx * uu + gz * vv
    rim_y = y0 + (gx * uu + gz * vv) * np.minimum(1.0, pad_r / np.maximum(r, 1e-6))
    cap = 0.55
    clamped = rim_y + cap * np.tanh((hh - rim_y) / cap)
    w_outer = _smooth(pad_r + skirt + 6.0, pad_r + skirt + 70.0, r)
    hh_near = clamped * (1.0 - w_outer) + hh * w_outer
    if notes and notes.get("sea_level") is not None:
        sl = float(notes["sea_level"])
        hh_near = np.where(hh <= sl + 0.05, np.minimum(hh, hh_near), np.maximum(sl + 0.05, hh_near))
    w = 1.0 - _smooth(pad_r, pad_r + skirt, r)
    h[i0:i1, j0:j1] = hh_near * (1.0 - w) + pad_y * w


# ---------------------------------------------------------------------------
# S3 LOWLAND & OLD PLACES CONTRACT (landforms and scene-site fields)
#
# Lowland `layout["form"]` variants (chosen per point by facts then crc32 hash):
#   - Plains:    "open" (broad low swells 2-5 m)
#                "dene" (wooded dip 3-6 m deep; narrow "river" water entry when facts have water, else dry hollow)
#                "ridge" (low ridge 6-12 m crossing the map, road over its shoulder)
#   - Scrubland: "heath" (rough knolls and sandy scars)
#                "gorse_hill" (one broad hill 10-20 m with gorse humps)
#                "broken" (small outcrops and gullies 2-5 m)
#   - Forest:    "glade" (open glade 40-70 m across inside close wood: no stand inside glade radius, denser around)
#                "ravine" (wooded ravine 8-15 m deep crossing the map, road along its rim)
#                "old_wood" (gently rolling, oldest trees: stands emitted with larger r where contract allows)
#   - Hills:     "rolling" (rolling hills 22-45 m)
#                "crest" (centre on a shoulder near a hill crest, ground falling away 20-40 m on one side)
#                "valley" (valley floor between two hills 25-45 m high)
#
# Scene-site fields on `layout["site"]` (all (x, z) and [x, z] in the host's local frame, metres; x east, z south;
# `yaw` in degrees clockwise from map north -z; terrain heightmap is already sculpted to match):
#   - Burial Mound:
#       site["barrow"] = {"x": float, "z": float, "len": float, "w": float, "h": float, "yaw": float}
#         An oval barrow mound centred at (x, z), length `len` (14-24 m) along EZ = (-sin(yaw), cos(yaw)),
#         width `w` (8-14 m) across EX = (cos(yaw), sin(yaw)), smooth crown `h` (2.5-4.5 m) above the site pad,
#         surrounded by a shallow ditch ring 0.5-1.0 m deep.
#   - Watchtower Ruin:
#       site["knoll"] = {"x": float, "z": float, "r": float, "h": float}
#         A steep-sided turf knoll centred at (x, z), radius `r` (7-10 m), crown height `h` (3-6 m) above the
#         site pad that the tower stump stands on.
#   - Overgrown Ruins:
#       site["footprint"] = [[[x, z], ...], ...]
#         One or two 4-corner rectangular rings `[x, z]` in the local frame (overall outline 12-24 m across)
#         marking the fallen building's wall lines on a level platform, with faint turf-covered wall banks
#         0.3-0.8 m high sculpted along the perimeter.
#   - Ancient Battlefield:
#       site["mounds"] = [{"x": float, "z": float, "r": float, "h": float}, ...]
#         2-4 low circular burial mounds of the dead (radius `r` 2.5-4.5 m, height `h` 0.6-1.2 m) on a slight
#         central rise inside the site pad.
#   - Logging Camp:
#       site["stumps"] = [{"x": float, "z": float, "r": float}, ...]
#         15-30 felled-tree stumps (`r` 0.25-0.5 m) scattered inside a 35-55 m wood clearing (no tree stands
#         inside the clearing) and outside `site["pad_r"]` and all roads/paths.
#   - Grazing Pasture, Nomad Camp, Scavenger's Tent, Charcoal Burner's Kiln:
#       Gently levelled clearing; no extra `site` fields beyond `{"kind", "pad_r", "clear_r"}` (and `site=None`
#       for the built `Charcoal Burner's Kiln`).
# ---------------------------------------------------------------------------
def _road_axis_brg(f, default_brg):
    s2, c2 = 0.0, 0.0
    for rpts in f.get("local_road_pts") or ():
        if len(rpts) >= 2:
            dx, dz = rpts[-1][0] - rpts[0][0], rpts[-1][1] - rpts[0][1]
            ln = math.hypot(dx, dz)
            if ln > 4.0:
                b = math.radians(2.0 * _bearing(dx, dz))
                s2 += ln * math.sin(b)
                c2 += ln * math.cos(b)
    if abs(s2) > 1e-6 or abs(c2) > 1e-6:
        return (0.5 * math.degrees(math.atan2(s2, c2))) % 180.0
    return float(default_brg) % 360.0


def _scale_disc_relief(arr, disc, lo, hi, want):
    span = float(arr[disc].max() - arr[disc].min())
    if span < 1e-6:
        return arr
    target = min(hi, max(lo, want))
    if span < lo or span > hi:
        arr = arr * (target / span)
    return arr


def _lowland(f, h, U, V, notes):
    """Sculpt the lowland biome landforms (Plains, Scrubland, Forest, Hills)."""
    biome = f["biome"]
    form = f.get("form")
    key = f["key"]
    R = np.hypot(U, V)
    disc = R <= 200.0
    clear_r = float(f["site"]["clear_r"]) if f.get("site") else 18.0
    out = h.copy()

    if biome == "Plains":
        if form == "open":
            # Broad low swells 2-5 m
            sw = 0.68 * _noise2(f"{key}|pl_sw1", 280.0) + 0.32 * _noise2(f"{key}|pl_sw2", 140.0)
            out = 0.45 * out + 1.5 * sw
            want = _band((2.5, 4.7), _unit(f"{key}|pl_open|amp"))
            span = float(out[disc].max() - out[disc].min())
            if span > 1e-6:
                out = out * (want / span)
        elif form == "dene":
            # Small wooded dip with a stream line (a narrow "river" water entry only if facts have water,
            # else a dry hollow 3-6 m deep)
            base_amp = _band((2.0, 3.2), _unit(f"{key}|pl_dene|base"))
            span0 = float(out[disc].max() - out[disc].min())
            if span0 > 1e-6:
                out = out * (base_amp / span0)
            bk = f.get("beck")
            if bk is not None:
                d_brg = float(bk["bearing"])
                d_dist = max(40.0, min(66.0, float(bk["dist"])))
            else:
                d_brg = (_road_axis_brg(f, _unit(f"{key}|dene|b") * 360.0) + 90.0) % 360.0
                d_dist = _band((40.0, 64.0), _unit(f"{key}|dene|d"))
            nx, nz = _dir(d_brg)
            tx, tz = -nz, nx
            S_dn = U * nx + V * nz
            T_dn = U * tx + V * tz
            meander = (
                d_dist
                + 11.0 * _noise1(f"{key}|dene|m1", 150.0, T_dn)
                + 3.8 * _noise1(f"{key}|dene|m2", 52.0, T_dn)
            )
            D_dn = np.abs(S_dn - meander)
            hw_dn = _band((16.0, 23.0), _unit(f"{key}|dene|hw"))
            dep_dn = _band((3.4, 5.6), _unit(f"{key}|dene|dep"))
            w_dn = (1.0 - _smooth(0.0, hw_dn, D_dn)) * _smooth(max(28.0, clear_r + 6.0), max(40.0, clear_r + 18.0), R)
            out = out - dep_dn * w_dn
            notes["dene_D"] = D_dn
            notes["dene_hw"] = hw_dn
            if bk is not None:
                tl = np.linspace(-HALF_MAP, HALF_MAP, 151)
                b_m = (
                    d_dist
                    + 11.0 * _noise1(f"{key}|dene|m1", 150.0, tl)
                    + 3.8 * _noise1(f"{key}|dene|m2", 52.0, tl)
                )
                b_line = [(float(m * nx + t * tx), float(m * nz + t * tz)) for m, t in zip(b_m, tl)]
                b_samples = _sample(out, [p[0] for p in b_line], [p[1] for p in b_line])
                b_lvl = float(np.percentile(b_samples, 35)) - 0.12
                bw = float(bk["width"])
                fx_b, fz_b = _dir(bk["flow"])
                notes.setdefault("creeks", []).append(
                    {"line": b_line, "width": bw, "hw": bw * 0.5, "level": b_lvl, "flow": (fx_b, fz_b), "D": D_dn}
                )
            out = _scale_disc_relief(out, disc, 3.2, 12.5, dep_dn + base_amp)
        else:
            # "ridge": a low ridge 6-12 m crossing the map, the road over its shoulder
            base_amp = _band((1.8, 2.8), _unit(f"{key}|pl_ridge|base"))
            span0 = float(out[disc].max() - out[disc].min())
            if span0 > 1e-6:
                out = out * (base_amp / span0)
            r_brg = _road_axis_brg(f, _unit(f"{key}|ridge|b") * 180.0)
            c_brg = (r_brg + 16.0) % 360.0
            ax_r, az_r = _dir(c_brg)
            nx_r, nz_r = -az_r, ax_r
            T_rg = U * ax_r + V * az_r
            S_rg = U * nx_r + V * nz_r - 14.0 * _noise1(f"{key}|ridge|m", 170.0, T_rg)
            sh_off = _band((32.0, 44.0), _unit(f"{key}|ridge|sh"))
            ridge_w = _band((52.0, 72.0), _unit(f"{key}|ridge|w"))
            ridge_h = _band((6.8, 11.0), _unit(f"{key}|ridge|h"))
            prof = np.exp(-((S_rg - sh_off) / ridge_w) ** 2) * (0.88 + 0.12 * _noise1(f"{key}|ridge|cr", 110.0, T_rg))
            out = out + ridge_h * prof
            out = _scale_disc_relief(out, disc, 6.2, 11.8, ridge_h + 1.2)

    elif biome == "Scrubland":
        if form == "heath":
            # Rough knolls, sandy scars
            kn = 2.6 * np.maximum(0.0, _noise2(f"{key}|heath_k1", 46.0)) + 1.3 * _noise2(f"{key}|heath_k2", 22.0)
            sc = -1.3 * np.maximum(0.0, _noise2(f"{key}|heath_s", 34.0) - 0.22) * _smooth(26.0, 38.0, R)
            out = 0.75 * out + kn + sc
            out = _scale_disc_relief(out, disc, 5.5, 13.5, _band((6.5, 11.5), _unit(f"{key}|heath|amp")))
        elif form == "gorse_hill":
            # One broad hill 10-20 m with gorse humps
            gh_h = _band((11.5, 18.5), _unit(f"{key}|ghill|h"))
            gh_brg = _unit(f"{key}|ghill|b") * 360.0
            gx_h, gz_h = _dir(gh_brg)
            gh_d = _band((38.0, 54.0), _unit(f"{key}|ghill|d"))
            D_gh = np.hypot(U - gx_h * gh_d, V - gz_h * gh_d)
            hill = gh_h * np.exp(-(D_gh / 115.0) ** 2)
            humps = (1.25 * np.maximum(0.0, _noise2(f"{key}|gorse_h1", 26.0))
                     + 0.65 * np.maximum(0.0, _noise2(f"{key}|gorse_h2", 14.0))) * _smooth(24.0, 36.0, R)
            out = 0.45 * out + hill + humps
            out = _scale_disc_relief(out, disc, 10.5, 19.5, gh_h + 1.5)
        else:
            # "broken": small outcrops and gullies 2-5 m
            out_rk = (1.0 - np.abs(_noise2(f"{key}|brk_r", 42.0))) ** 2 * 3.0
            out = 0.70 * out + out_rk * _smooth(24.0, 36.0, R)
            for g_i in range(3):
                g_brg = (_unit(f"{key}|brk|gb|{g_i}") * 180.0 + g_i * 55.0) % 180.0
                nx_g, nz_g = _dir(g_brg)
                tx_g, tz_g = -nz_g, nx_g
                Sg = U * nx_g + V * nz_g
                Tg = U * tx_g + V * tz_g
                g_off = (1.0 if g_i % 2 == 0 else -1.0) * (42.0 + 32.0 * g_i + 16.0 * _unit(f"{key}|brk|go|{g_i}"))
                gm = g_off + 9.0 * _noise1(f"{key}|brk|gm|{g_i}", 90.0, Tg)
                Dg = np.abs(Sg - gm)
                g_dep = _band((2.4, 4.6), _unit(f"{key}|brk|gd|{g_i}"))
                g_hw = _band((9.0, 14.0), _unit(f"{key}|brk|gw|{g_i}"))
                wg = (1.0 - _smooth(0.0, g_hw, Dg)) * _smooth(30.0, 42.0, R)
                out = out - g_dep * wg
            notes["broken_scrub"] = True
            out = _scale_disc_relief(out, disc, 5.5, 14.5, _band((7.0, 12.0), _unit(f"{key}|brk|amp")))

    elif biome == "Forest":
        if form == "glade":
            # Open glade 40-70 m across inside close wood (no stand inside glade radius, denser around)
            glade_d = _band((42.0, 68.0), _unit(f"{key}|glade|d"))
            glade_r = round(glade_d * 0.5, 2)
            if f.get("site") is not None:
                glade_r = max(glade_r, round(float(f["site"]["clear_r"]) + 0.5, 2))
            notes["glade_r"] = glade_r
            rim_lift = 1.6 * _smooth(glade_r * 0.7, glade_r + 28.0, R)
            w_gl = 1.0 - _smooth(glade_r * 0.65, glade_r + 14.0, R)
            out = out * (1.0 - 0.65 * w_gl) + rim_lift
            out = _scale_disc_relief(out, disc, 5.5, 16.0, _band((7.5, 14.0), _unit(f"{key}|glade|amp")))
        elif form == "ravine":
            # Wooded ravine 8-15 m deep crossing the map, the road along its rim
            r_brg = _road_axis_brg(f, _unit(f"{key}|rav|b") * 180.0)
            ax_v, az_v = _dir(r_brg)
            nx_v, nz_v = -az_v, ax_v
            T_rv = U * ax_v + V * az_v
            S_rv = U * nx_v + V * nz_v
            rav_hw = _band((18.0, 25.0), _unit(f"{key}|rav|hw"))
            side_rv = 1.0 if (_seed(f"{key}|rav|side") % 2 == 0) else -1.0
            rav_off = side_rv * (max(34.0, clear_r + 14.0) + rav_hw)
            meander_rv = (
                rav_off
                + 10.0 * _noise1(f"{key}|rav|m1", 150.0, T_rv)
                + 3.5 * _noise1(f"{key}|rav|m2", 50.0, T_rv)
            )
            D_rv = np.abs(S_rv - meander_rv)
            rav_dep = _band((8.8, 14.2), _unit(f"{key}|rav|dep"))
            w_rv = (1.0 - _smooth(0.0, rav_hw, D_rv) ** 1.25) * _smooth(max(28.0, clear_r + 6.0), max(40.0, clear_r + 18.0), R)
            out = 0.60 * out - rav_dep * w_rv
            out = _scale_disc_relief(out, disc, 9.5, 25.5, rav_dep + 5.5)
        else:
            # "old_wood": gently rolling, the oldest trees (emit existing stands with larger r where contract allows)
            notes["old_wood"] = True
            sw = _noise2(f"{key}|oldw", 220.0)
            out = 0.65 * out + 2.0 * sw
            out = _scale_disc_relief(out, disc, 5.5, 15.5, _band((7.0, 13.5), _unit(f"{key}|oldw|amp")))

    elif biome == "Hills":
        if form == "crest":
            # Near a hill crest with a long view: centre on a shoulder, ground falling away on one side 20-40 m
            _g, aspect = f["tilt"]
            dx, dz = _dir(aspect)
            tx, tz = -dz, dx
            S_cr = U * dx + V * dz
            T_cr = U * tx + V * tz
            crest_up = _band((5.0, 8.5), _unit(f"{key}|crest|up"))
            up_term = crest_up * np.exp(-((S_cr + 58.0) / 48.0) ** 2) * np.exp(-(T_cr / 155.0) ** 2)
            drop = _band((23.0, 36.0), _unit(f"{key}|crest|drop"))
            s_wob = S_cr + 12.0 * _noise1(f"{key}|crest|w", 140.0, T_cr)
            fall_term = -drop * _smooth(26.0, 195.0, s_wob)
            out = 0.36 * out + up_term + fall_term
            w_sh = 1.0 - _smooth(24.0, 42.0, R)
            out = out * (1.0 - 0.72 * w_sh)
            out = _scale_disc_relief(out, disc, 22.0, 62.0, drop + crest_up + 4.0)
        elif form == "valley":
            # In a valley floor between two hills 25-45 m high
            v_brg = _road_axis_brg(f, f["tilt"][1])
            ax_v, az_v = _dir(v_brg)
            nx_v, nz_v = -az_v, ax_v
            T_vl = U * ax_v + V * az_v
            S_vl = U * nx_v + V * nz_v - 14.0 * _noise1(f"{key}|val|m", 170.0, T_vl)
            h_pos = _band((27.0, 42.0), _unit(f"{key}|val|hp"))
            h_neg = _band((27.0, 42.0), _unit(f"{key}|val|hn"))
            w_pos = _smooth(28.0, 155.0, S_vl) * (0.85 + 0.15 * _noise1(f"{key}|val|np", 120.0, T_vl))
            w_neg = _smooth(28.0, 155.0, -S_vl) * (0.85 + 0.15 * _noise1(f"{key}|val|nn", 120.0, T_vl))
            out = 0.28 * out + h_pos * w_pos + h_neg * w_neg
            w_fl = 1.0 - _smooth(22.0, 38.0, R)
            out = out * (1.0 - 0.72 * w_fl)
            out = _scale_disc_relief(out, disc, 25.0, 62.0, max(h_pos, h_neg) + 3.0)
        else:
            # "rolling": today's Hills
            if f.get("site") is not None:
                w_sh = 1.0 - _smooth(26.0, 46.0, R)
                out = out * (1.0 - 0.55 * w_sh)
            out = _scale_disc_relief(out, disc, 20.0, 60.0, f["amp"])

    c_shift = float(out[SIDE // 2, SIDE // 2])
    if abs(c_shift) > 1e-9:
        out -= c_shift
        for cr in notes.get("creeks", []):
            cr["level"] -= c_shift
    a_p, gx_p, gz_p = _far_plane(out, U, V, R)
    far_p = a_p + gx_p * U + gz_p * V
    w_b = _smooth(BLEND_IN, BLEND_OUT, R)
    out = out * (1.0 - w_b) + far_p * w_b
    return out


def _seg_dist_grid(U, V, p0, p1):
    """Distance from each cell (U, V) to line segment p0 -> p1."""
    x0, z0 = p0
    x1, z1 = p1
    dx, dz = x1 - x0, z1 - z0
    l2 = dx * dx + dz * dz
    if l2 < 1e-9:
        return np.hypot(U - x0, V - z0)
    t = np.clip(((U - x0) * dx + (V - z0) * dz) / l2, 0.0, 1.0)
    return np.hypot(U - (x0 + t * dx), V - (z0 + t * dz))


def _sculpt_site(f, h, U, V, notes, line_d, road_w_at):
    """Populate and sculpt the S3 scene-site ground fields on `f['site']`."""
    site = f.get("site")
    if site is None:
        return
    kind = site["kind"]
    key = f["key"]
    cx, cz = f["center"]
    pad_r = float(site["pad_r"])
    clear_r = float(site["clear_r"])

    if kind == "Burial Mound":
        b_len = round(_band((15.0, 22.0), _unit(f"{key}|barrow|len")), 2)
        b_w = min(14.0, round(b_len * _band((0.55, 0.66), _unit(f"{key}|barrow|w")), 2))
        b_h = round(_band((2.8, 4.2), _unit(f"{key}|barrow|h")), 2)
        b_yaw = round(_unit(f"{key}|barrow|yaw") * 180.0, 2)
        site["barrow"] = {"x": round(cx, 2), "z": round(cz, 2), "len": b_len, "w": b_w, "h": b_h, "yaw": b_yaw}
        th = math.radians(b_yaw)
        ca, sa = math.cos(th), math.sin(th)
        u_maj = -U * sa + V * ca
        u_min = U * ca + V * sa
        a_m, b_m = b_len * 0.5, b_w * 0.5
        q = np.hypot(u_maj / a_m, u_min / b_m)
        q_out = 1.34
        ditch_d = _band((0.68, 0.96), _unit(f"{key}|barrow|ditch"))
        mound = np.where(q <= 1.0, b_h * (np.cos(0.5 * math.pi * np.clip(q, 0.0, 1.0)) ** 1.5), 0.0)
        t_d = np.clip((q - 1.0) / (q_out - 1.0), 0.0, 1.0)
        ditch = np.where((q > 1.0) & (q < q_out), -ditch_d * (np.sin(math.pi * t_d) ** 0.8), 0.0)
        h += mound + ditch

    elif kind == "Watchtower Ruin":
        k_r = round(_band((7.0, 9.5), _unit(f"{key}|knoll|r")), 2)
        k_h = round(_band((3.3, 5.7), _unit(f"{key}|knoll|h")), 2)
        site["knoll"] = {"x": round(cx, 2), "z": round(cz, 2), "r": k_r, "h": k_h}
        R = np.hypot(U, V)
        ang = np.arctan2(V, U)
        r_eff = k_r * (1.0 + 0.05 * np.cos(3.0 * ang + _unit(f"{key}|knoll|ph") * 2.0 * math.pi))
        lift = np.where(R < r_eff, k_h * (1.0 - _smooth(2.2, r_eff, R)), 0.0)
        h += lift

    elif kind == "Overgrown Ruins":
        yaw = _unit(f"{key}|ruin|yaw") * 180.0
        th = math.radians(yaw)
        ca, sa = math.cos(th), math.sin(th)

        def rot_uv(du, dv):
            return (du * ca - dv * sa, du * sa + dv * ca)

        two_rings = (_seed(f"{key}|ruin|n") % 2 == 1)
        rects_uv = []
        if two_rings:
            l1 = _band((11.5, 14.5), _unit(f"{key}|ruin|l1"))
            w1 = _band((7.2, 9.4), _unit(f"{key}|ruin|w1"))
            l2 = _band((6.0, 8.2), _unit(f"{key}|ruin|l2"))
            w2 = _band((5.2, 7.0), _unit(f"{key}|ruin|w2"))
            u1 = -0.5 * l2 + 0.4
            u2 = u1 + 0.5 * l1 + 0.5 * l2 - 0.8
            v2 = (w1 - w2) * 0.5
            rects_uv.append([
                rot_uv(u1 - l1 * 0.5, -w1 * 0.5),
                rot_uv(u1 + l1 * 0.5, -w1 * 0.5),
                rot_uv(u1 + l1 * 0.5, w1 * 0.5),
                rot_uv(u1 - l1 * 0.5, w1 * 0.5),
            ])
            rects_uv.append([
                rot_uv(u2 - l2 * 0.5, v2 - w2 * 0.5),
                rot_uv(u2 + l2 * 0.5, v2 - w2 * 0.5),
                rot_uv(u2 + l2 * 0.5, v2 + w2 * 0.5),
                rot_uv(u2 - l2 * 0.5, v2 + w2 * 0.5),
            ])
        else:
            l1 = _band((14.0, 20.0), _unit(f"{key}|ruin|l1"))
            w1 = _band((8.0, 11.2), _unit(f"{key}|ruin|w1"))
            rects_uv.append([
                rot_uv(-l1 * 0.5, -w1 * 0.5),
                rot_uv(l1 * 0.5, -w1 * 0.5),
                rot_uv(l1 * 0.5, w1 * 0.5),
                rot_uv(-l1 * 0.5, w1 * 0.5),
            ])
        site["footprint"] = [
            [[round(u + cx, 2), round(v + cz, 2)] for u, v in ring]
            for ring in rects_uv
        ]
        D_wall = np.full(U.shape, np.inf)
        for r_idx, ring in enumerate(rects_uv):
            for e_idx in range(len(ring)):
                p0 = ring[e_idx]
                p1 = ring[(e_idx + 1) % len(ring)]
                if r_idx == 0 and e_idx == 0:
                    # Leave a doorway gap in the middle of the front wall
                    mx, mz = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
                    elen = max(1e-6, math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
                    tx, tz = (p1[0] - p0[0]) / elen, (p1[1] - p0[1]) / elen
                    g0 = (mx - tx * 1.2, mz - tz * 1.2)
                    g1 = (mx + tx * 1.2, mz + tz * 1.2)
                    D_wall = np.minimum(D_wall, _seg_dist_grid(U, V, p0, g0))
                    D_wall = np.minimum(D_wall, _seg_dist_grid(U, V, g1, p1))
                else:
                    D_wall = np.minimum(D_wall, _seg_dist_grid(U, V, p0, p1))
        bank_h = _band((0.45, 0.78), _unit(f"{key}|ruin|bh"))
        mod = np.clip(0.85 + 0.20 * _noise2(f"{key}|ruin_w", 10.0), 0.80, 1.10)
        h += bank_h * (1.0 - _smooth(0.30, 1.65, D_wall)) * mod

    elif kind == "Ancient Battlefield":
        n_m = 2 + (_seed(f"{key}|mounds|n") % 3)
        R = np.hypot(U, V)
        rise_h = _band((0.22, 0.42), _unit(f"{key}|bf|rise"))
        h += np.where(R < 14.0, rise_h * (1.0 - _smooth(2.0, 14.0, R)), 0.0)
        a0 = _unit(f"{key}|mounds|a0") * 2.0 * math.pi
        mounds = []
        for k in range(n_m):
            ang = a0 + 2.0 * math.pi * k / n_m + (_unit(f"{key}|mound|{k}|da") - 0.5) * 0.50
            dist = _band((5.0, 10.0), _unit(f"{key}|mound|{k}|d"))
            mu, mv = dist * math.cos(ang), dist * math.sin(ang)
            mr = round(_band((2.6, 4.2), _unit(f"{key}|mound|{k}|r")), 2)
            mh = round(_band((0.65, 1.15), _unit(f"{key}|mound|{k}|h")), 2)
            Dm = np.hypot(U - mu, V - mv)
            h += np.where(Dm < mr * 1.2, mh * (1.0 - _smooth(0.0, mr * 1.2, Dm)), 0.0)
            mounds.append({"x": round(mu + cx, 2), "z": round(mv + cz, 2), "r": mr, "h": mh})
        site["mounds"] = mounds

    elif kind == "Logging Camp":
        clear_d = _band((43.0, 53.0), _unit(f"{key}|lcamp|cd"))
        clearing_r = round(clear_d * 0.5, 2)
        notes["clearing_r"] = clearing_r
        want_stumps = 16 + (_seed(f"{key}|stumps|n") % 14)
        stumps = []
        r_in = pad_r + 0.65
        r_out = min(clear_r, clearing_r) - 0.65
        for attempt in range(want_stumps * 14):
            if len(stumps) >= want_stumps:
                break
            ang = (2.0 * math.pi * (attempt * 0.61803398875 + _unit(f"{key}|stump|{attempt}|a"))) % (2.0 * math.pi)
            fr = _unit(f"{key}|stump|{attempt}|d")
            sd = math.sqrt(r_in * r_in + fr * (r_out * r_out - r_in * r_in))
            sr = round(_band((0.26, 0.49), _unit(f"{key}|stump|{attempt}|r")), 2)
            su = sd * math.cos(ang)
            sv = sd * math.sin(ang)
            if sd - sr <= pad_r + 0.05 or sd + sr >= min(clear_r, clearing_r) - 0.05:
                continue
            i, j = int(sv + HALF_MAP), int(su + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            if line_d[i, j] <= road_w_at(su, sv) * 0.5 + sr + 1.2:
                continue
            if any(math.hypot(su - prev["x"] + cx, sv - prev["z"] + cz) < (sr + prev["r"] + 0.9) for prev in stumps):
                continue
            stumps.append({"x": round(su + cx, 2), "z": round(sv + cz, 2), "r": sr})
        site["stumps"] = stumps


# ---------------------------------------------------------------------------
# The roads, the track and the paths
# ---------------------------------------------------------------------------
def _local_roads(conn, f, hidden=None):
    """The world's roads near the host, in local offsets from the centre: [{cls, w, pts, ends, to}]."""
    if hidden is None:
        hidden = f.get("_hidden")
    cx, cz = f["center"]
    ax, ay = f["anchor"]
    wx, wy = f["world"]
    win = HALF_MAP + 150.0                  # the window a road is worked in (metres from the centre)
    out = []
    for a, b, cost, pts in world_roads(conn, hidden=hidden):
        loc = [(ax + (x - wx) * M_PER_UNIT - cx, ay + (y - wy) * M_PER_UNIT - cz) for x, y in pts]
        # the stretches of it that cross the window, densified at 6 m, each point with its distance s
        # along the WHOLE road (so its wander is the road's own, wherever the window cuts it)
        pieces, cur, s0 = [], [], 0.0
        for (x0, z0), (x1, z1) in zip(loc[:-1], loc[1:]):
            seg = math.hypot(x1 - x0, z1 - z0)
            if (max(x0, x1) < -win or min(x0, x1) > win or max(z0, z1) < -win or min(z0, z1) > win):
                if len(cur) >= 2:
                    pieces.append(cur)
                cur = []
            else:
                n = max(1, int(math.ceil(seg / 6.0)))
                for k in range(n + 1):
                    if cur and k == 0:
                        continue
                    fr = k / n
                    cur.append((x0 + (x1 - x0) * fr, z0 + (z1 - z0) * fr, s0 + seg * fr))
            s0 += seg
        if len(cur) >= 2:
            pieces.append(cur)
        if not pieces:
            continue
        cls = "kings" if cost == 1 else "local"
        rid = f"{a}|{b}"
        ends = (loc[0], loc[-1])
        for piece in pieces:
            s = np.array([p[2] for p in piece])
            # a meander (a real road wanders), about its own line; none where it meets its places.
            # On the high ground the road is re-routed and graded to the contours later (_reroute_steep_roads),
            # so it keeps the old gentle wobble. Everywhere else a world road is a straight line between two
            # places, and 4 m of wobble across the 600 m map read as a surveyor's line with two rails in it
            # (bug 10-30, Stonehollow Coastline): it swings in long bends (two scales of the road's own noise,
            # so a window cut anywhere along it sees the same road).
            if f.get("biome") in HIGH:
                wob = 4.0 * _noise1(f"{rid}|wob", 120.0, s)
            else:
                wob = 30.0 * _noise1(f"{rid}|bend", 320.0, s) + 10.0 * _noise1(f"{rid}|wob", 110.0, s)
            moved = []
            for k, (x, z, _s) in enumerate(piece):
                if k == 0 or k == len(piece) - 1:
                    moved.append((x, z))
                    continue
                px, pz = piece[k + 1][0] - piece[k - 1][0], piece[k + 1][1] - piece[k - 1][1]
                ll = math.hypot(px, pz) or 1.0
                fade = float(_smooth(0.0, 40.0, min(math.hypot(x - e[0], z - e[1]) for e in ends)))
                moved.append((x - pz / ll * wob[k] * fade, z + px / ll * wob[k] * fade))
            out.append({"cls": cls, "w": ROAD_W[cls], "pts": _chaikin(moved, 2), "a": a, "b": b})
    return out


def _keep_out(pts, centre, radius):
    """Push a road's points out of a disc about the building or set-piece (a road never runs through the house)."""
    cu, cv = centre
    dense = _densify(pts, 3.0)
    n = len(dense)
    raw = []
    for idx, (x, z) in enumerate(dense):
        d = math.hypot(x - cu, z - cv)
        if d < radius:
            if d < 0.5:
                # A point at or within 0.5 m of the centre has no radial direction of its own (0/0):
                # give it the direction of its neighbour along the line.
                dx, dz = 0.0, 0.0
                for step in range(1, n):
                    for nb in (idx - step, idx + step):
                        if 0 <= nb < n:
                            qx, qz = dense[nb][0] - cu, dense[nb][1] - cv
                            qd = math.hypot(qx, qz)
                            if qd >= 0.5:
                                dx, dz = qx / qd, qz / qd
                                break
                    if dx != 0.0 or dz != 0.0:
                        break
                if dx == 0.0 and dz == 0.0:
                    dx, dz = 1.0, 0.0
                x, z = cu + dx * radius, cv + dz * radius
            else:
                k = radius / max(d, 1e-6)
                x, z = cu + (x - cu) * k, cv + (z - cv) * k
            raw.append((x, z, True))
        else:
            raw.append((x, z, False))
    out = []
    prev_pushed = False
    for idx, (x, z, pushed) in enumerate(raw):
        if out and pushed and prev_pushed:
            px, pz = out[-1]
            a0 = math.atan2(pz - cv, px - cu)
            a1 = math.atan2(z - cv, x - cu)
            dth = (a1 - a0 + math.pi) % (2.0 * math.pi) - math.pi
            if abs(dth) > 0.96 * math.pi:
                dth = math.copysign(abs(dth), 1.0 if dth >= 0.0 else -1.0)
            arc = abs(dth) * radius
            if arc > 2.5:
                steps = max(2, int(math.ceil(arc / 2.5)))
                for s in range(1, steps):
                    th = a0 + dth * (s / steps)
                    out.append((cu + radius * math.cos(th), cv + radius * math.sin(th)))
            elif math.hypot(x - px, z - pz) < 0.8 and idx < len(raw) - 1:
                continue
        out.append((x, z))
        prev_pushed = pushed
    if len(out) >= 3 and math.hypot(out[-1][0] - out[-2][0], out[-1][1] - out[-2][1]) < 0.5:
        out.pop(-2)
    sm = _chaikin(out, 1)
    fixed = []
    for x, z in sm:
        d = math.hypot(x - cu, z - cv)
        if d < radius:
            k = radius / max(d, 1e-6)
            x, z = cu + (x - cu) * k, cv + (z - cv) * k
        fixed.append((x, z))
    return fixed


def _site_shift(roads, paths, clear_r):
    """Move the roads' junction off a scene site (in place): every road and path point p becomes
    p + J * fall(|p|), J the junction's new place (beside the site, opposite the widest gap between the road
    arms) and fall 1 inside |J|, easing to 0 by |J| + 60 m. No roads near the site: nothing moves."""
    angs = []
    for r in roads:
        for x, z in _densify(r["pts"], 4.0):
            if 8.0 < math.hypot(x, z) < 50.0:
                angs.append(math.atan2(z, x))
    if not angs:
        return
    angs.sort()
    gap, mid = -1.0, 0.0
    for k, a in enumerate(angs):
        b = angs[(k + 1) % len(angs)] + (2.0 * math.pi if k == len(angs) - 1 else 0.0)
        if b - a > gap:
            gap, mid = b - a, (a + b) * 0.5
    w = max((r["w"] for r in roads), default=ROAD_W["track"])
    jr = clear_r + w * 0.5 + 6.0
    jx, jz = -jr * math.cos(mid), -jr * math.sin(mid)

    def move(pts):
        out = []
        for x, z in _densify(pts, 3.0):
            d = math.hypot(x, z)
            f = 1.0 - _smooth(jr, jr + 60.0, d)
            out.append((x + jx * f, z + jz * f))
        return _simplify(out, 0.3)

    for r in roads:
        r["pts"] = move(r["pts"])
    for p in paths:
        p["pts"] = move(p["pts"])


def _doubles_back(qa, qb):
    """Would joining qa's end to qb's start turn the road back on itself (more than 110 degrees)? Two arms that
    leave a junction on nearly the same bearing are two roads meeting, not one road (joined, the bend easing
    made a hairpin loop of them: bench S2, the Hills crossroads)."""
    A = _densify(qa, 2.0)
    B = _densify(qb, 2.0)
    if len(A) < 2 or len(B) < 2:
        return False
    a0, a1 = A[max(0, len(A) - 5)], A[-1]
    b0, b1 = B[0], B[min(len(B) - 1, 4)]
    ux, uz = a1[0] - a0[0], a1[1] - a0[1]
    vx, vz = b1[0] - b0[0], b1[1] - b0[1]
    lu, lv = math.hypot(ux, uz), math.hypot(vx, vz)
    if lu < 1e-6 or lv < 1e-6:
        return False
    c = max(-1.0, min(1.0, (ux * vx + uz * vz) / (lu * lv)))
    return math.degrees(math.acos(c)) > 110.0


def _tidy_roads(roads, notes, keep_c, keep_r, site, join=True):
    """The roads as the user expects them (bench S1 notes: "the roads don't merge nicely", "rounded road
    end", "road going into the sea", a V where two roads met at the centre):
      1. pieces whose ends meet (within 4 m) are ONE road - no pair of butting ends;
      2. no sharp corner: any bend of more than 35 degrees over 6 m either side is eased into a curve
         (a quadratic through the corner over up to 22 m each way);
      3. no road into the sea or a lagoon (a river keeps its fords): the pieces in that water are cut away;
    then the house's and the set-piece's keep-outs again, so a curve never swings into either."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from shapely.prepared import prep
    rank = {"kings": 0, "local": 1, "track": 2}
    out = [dict(r) for r in roads if len(r.get("pts") or []) >= 2]
    # 1. join butting ends (never at a Ferry Crossing: its two banks' roads stay apart across the water)
    merged = join
    while merged:
        merged = False
        for a in range(len(out)):
            for b in range(a + 1, len(out)):
                if out[a].get("track") or out[b].get("track") or "track" in (out[a]["cls"], out[b]["cls"]):
                    continue    # a road may narrow into its track end to end: that is a junction
                pa, pb = out[a]["pts"], out[b]["pts"]
                for ra, rb in ((False, False), (False, True), (True, False), (True, True)):
                    qa = list(reversed(pa)) if ra else pa
                    qb = list(reversed(pb)) if rb else pb
                    if math.hypot(qa[-1][0] - qb[0][0], qa[-1][1] - qb[0][1]) < 4.0 and not _doubles_back(qa, qb):
                        best = out[a] if rank.get(out[a]["cls"], 3) <= rank.get(out[b]["cls"], 3) else out[b]
                        joined = dict(best)
                        joined["pts"] = qa + qb[1:]
                        joined["w"] = max(out[a]["w"], out[b]["w"])
                        out = [r for k, r in enumerate(out) if k not in (a, b)] + [joined]
                        merged = True
                        break
                if merged:
                    break
            if merged:
                break
    def _ease_bends(pts, keep_discs=()):
        P = _densify(pts, 2.0)
        if len(P) < 7:
            return pts
        start_pt, end_pt = tuple(pts[0]), tuple(pts[-1])
        for _ in range(28):
            n = len(P)
            best = None
            for k, lim in ((3, 35.0), (4, 52.0)):
                for i in range(k, n - k):
                    ax, az = P[i][0] - P[i - k][0], P[i][1] - P[i - k][1]
                    bx, bz = P[i + k][0] - P[i][0], P[i + k][1] - P[i][1]
                    la, lb = math.hypot(ax, az), math.hypot(bx, bz)
                    if la < 1e-6 or lb < 1e-6:
                        continue
                    c = max(-1.0, min(1.0, (ax * bx + az * bz) / (la * lb)))
                    t = math.degrees(math.acos(c))
                    if t >= lim and (best is None or t - lim > best[0]):
                        best = (t - lim, i)
            if best is None:
                break
            i = best[1]
            m = 11
            a_i, b_i = max(0, i - m), min(n - 1, i + m)
            A, C, B = P[a_i], P[i], P[b_i]
            steps = max(4, int((math.hypot(C[0] - A[0], C[1] - A[1]) + math.hypot(B[0] - C[0], B[1] - C[1])) / 2.0))
            curve = []
            for s_ in range(steps + 1):
                u = s_ / steps
                x = (1 - u) ** 2 * A[0] + 2 * (1 - u) * u * C[0] + u * u * B[0]
                z = (1 - u) ** 2 * A[1] + 2 * (1 - u) * u * C[1] + u * u * B[1]
                for (cu, cv), rad in keep_discs:
                    d = math.hypot(x - cu, z - cv)
                    if d < rad:
                        x, z = (cu + rad, cv) if d < 1e-6 else (cu + (x - cu) * (rad / d), cv + (z - cv) * (rad / d))
                curve.append((x, z))
            P = P[:a_i] + curve + P[b_i + 1:]
            P = _densify(P, 2.0)
        P[0] = start_pt
        P[-1] = end_pt
        out_p = _simplify(P, 0.3)
        if keep_discs:
            fixed = []
            for x, z in out_p:
                for (cu, cv), rad in keep_discs:
                    d = math.hypot(x - cu, z - cv)
                    if d < rad:
                        x, z = (cu + rad, cv) if d < 1e-6 else (cu + (x - cu) * (rad / d), cv + (z - cv) * (rad / d))
                fixed.append((x, z))
            return fixed
        return out_p

    # 2. ease sharp bends
    for r in out:
        r["pts"] = _ease_bends(r["pts"])
    # 3. house and set-piece keep-outs, then re-ease any corners _keep_out introduced around the disc
    for r in out:
        if r.get("track") or r["cls"] == "track":
            continue    # the track runs TO the door: the house's keep-out is not for it
        discs = []
        if keep_c is not None:
            r["pts"] = _keep_out(r["pts"], keep_c, keep_r)
            discs.append((keep_c, keep_r))
        if site is not None:
            sr = float(site["clear_r"]) + r["w"] * 0.5 + 1.5
            r["pts"] = _keep_out(r["pts"], (0.0, 0.0), sr)
            discs.append(((0.0, 0.0), sr))
        if discs:
            r["pts"] = _ease_bends(r["pts"], keep_discs=discs)
    # 4. no road into the sea or a lagoon
    polys = []
    for ring in notes.get("sea_poly") or []:
        if len(ring) >= 3:
            polys.append(Polygon(ring).buffer(0))
    for lg in notes.get("lagoons", []):
        if lg.get("poly") and len(lg["poly"]) >= 3:
            polys.append(Polygon(lg["poly"]).buffer(0))
    if polys:
        wet = prep(unary_union(polys))
        cut = []
        for r in out:
            cur = []
            for x, z in _densify(r["pts"], 3.0):
                if wet.contains(Point(x, z)):
                    if len(cur) >= 2:
                        cut.append(dict(r, pts=cur))
                    cur = []
                else:
                    cur.append((x, z))
            if len(cur) >= 2:
                cut.append(dict(r, pts=cur))
        out = [r for r in cut if _length(r["pts"]) >= 12.0]
    return out


def _dijkstra(cost_h, blocked, extra, start, goal, high_slope=False):
    """The cheapest 8-way walk (plus shallow contour-following knight steps when `high_slope` is True) on the
    router grid from `start` (a, b) to any cell of the bool array `goal`."""
    import heapq
    n = cost_h.shape[0]
    INF = float("inf")
    dist = np.full((n, n), INF)
    prev = {}
    a0, b0 = start
    dist[a0, b0] = 0.0
    heap = [(0.0, a0, b0)]
    steps = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
             (-1, -1, 1.4142), (-1, 1, 1.4142), (1, -1, 1.4142), (1, 1, 1.4142)]
    if high_slope:
        steps = steps + [
            (-1, -2, 2.2361), (-1, 2, 2.2361), (1, -2, 2.2361), (1, 2, 2.2361),
            (-2, -1, 2.2361), (-2, 1, 2.2361), (2, -1, 2.2361), (2, 1, 2.2361),
            (-1, -3, 3.1623), (-1, 3, 3.1623), (1, -3, 3.1623), (1, 3, 3.1623),
            (-3, -1, 3.1623), (-3, 1, 3.1623), (3, -1, 3.1623), (3, 1, 3.1623),
        ]
    hit = None
    while heap:
        dcur, a, b = heapq.heappop(heap)
        if dcur > dist[a, b]:
            continue
        if goal[a, b]:
            hit = (a, b)
            break
        ha = cost_h[a, b]
        for da, db, ln in steps:
            na, nb = a + da, b + db
            if na < 0 or nb < 0 or na >= n or nb >= n or blocked[na, nb]:
                continue
            L = ln * GRID
            grade = abs(cost_h[na, nb] - ha) / L
            if high_slope:
                over = max(0.0, grade - 0.10)
                c = L * (1.0 + 45.0 * grade * grade + 600.0 * over * over) * (12.0 if grade > 0.35 else 1.0) + extra[na, nb]
            else:
                c = L * (1.0 + 30.0 * grade * grade) * (8.0 if grade > 0.5 else 1.0) + extra[na, nb]
            nd = dcur + c
            if nd < dist[na, nb]:
                dist[na, nb] = nd
                prev[(na, nb)] = (a, b)
                heapq.heappush(heap, (nd, na, nb))
    if hit is None:
        return None
    path = [hit]
    while path[-1] != (a0, b0):
        path.append(prev[path[-1]])
    path.reverse()
    return path


def _cell_of(u, v):
    n = int(SIDE * CELL / GRID)
    return (min(n - 1, max(0, int((v + HALF_MAP) / GRID))), min(n - 1, max(0, int((u + HALF_MAP) / GRID))))


def _cell_xy(a, b):
    return (-HALF_MAP + (b + 0.5) * GRID, -HALF_MAP + (a + 0.5) * GRID)


def _fence_cells(fences):
    """The router cells a fence's line runs through, its GATE left open: `fences` is [(ring, gate | None)],
    local metres. Marked 4-connected (a diagonal step between two marked cells marks a corner cell too), so
    the 8-way walk cannot slip through the line's staircase. The gate's opening is ~2 cells wide (the router's
    cell is 4 m, the gate's gap 3.2-3.7 m)."""
    cells = set()
    for ring, gate in fences:
        if not ring or len(ring) < 2:
            continue
        prev = None
        for x, z in _densify(ring, 0.5):
            if gate is not None and math.hypot(x - gate[0], z - gate[1]) < 4.5:
                prev = None
                continue
            c = _cell_of(x, z)
            if prev is not None and prev[0] != c[0] and prev[1] != c[1]:
                cells.add((prev[0], c[1]))
            cells.add(c)
            prev = c
    return cells


def _fences_local(lm, cx, cz):
    """[(ring, gate | None)] in local metres: the landmark's palisades, fences and walls (massing `palisade`)
    and its pens. Bug 10-29: the router did not know them, and a track ran through a farmyard's fence."""
    out = []
    if not lm:
        return out
    for b in lm.get("massing") or []:
        if b.get("shape") == "palisade" and b.get("ring") and len(b["ring"]) >= 3:
            g = b.get("gate")
            out.append(([(float(x) - cx, float(z) - cz) for x, z in b["ring"]],
                        (float(g[0]) - cx, float(g[1]) - cz) if g else None))
    for p in lm.get("pens") or []:
        poly = p.get("poly")
        if poly and len(poly) >= 3:
            ring = [(float(x) - cx, float(z) - cz) for x, z in poly]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            g = p.get("gate")
            out.append((ring, (float(g[0]) - cx, float(g[1]) - cz) if g else None))
    return out


def _bridge_ends(f, dl, s0, D, hw):
    """The two ends of a bridge over a channel (centre hw wide, distance field D) that the road `dl` crosses at s0:
    a hw + 3 m either side along the road. Under crossing rule 2 an oblique crossing's ends are walked on until they
    stand clear of the water (an end a hw + 3 m along the road is only (hw + 3) sin(angle) from the channel)."""
    ends = []
    for sgn in (-1.0, 1.0):
        s = s0 + sgn * (hw + 3.0)
        if int(f.get("crossing_rule") or 0) >= 2:
            for _ in range(80):
                q = dl.interpolate(min(max(s, 0.0), dl.length))
                if float(D[min(SIDE - 1, max(0, int(q.y + HALF_MAP))), min(SIDE - 1, max(0, int(q.x + HALF_MAP)))]) >= hw + 2.0:
                    break
                s += sgn
        ends.append(dl.interpolate(min(max(s, 0.0), dl.length)))
    return ends


def _river_kind(f, cls, notes=None):
    """(PLAN_CT2 X1) What a road of class `cls` builds over this scene's river (db/crossings.crossing_kind); None
    without a river or in a world forged before the rule (every crossing a ford, as it always was). The water a road
    meets is the channel the map draws (notes["river"]["width"]): a braided river-rule river's record width is the
    whole braid's (R8: 115 m) while its main channel is a 30 m thread, and the whole braid sent every road to a ferry
    (cut at the banks, a way that ended at the water)."""
    if int(f.get("crossing_rule") or 0) < 2 or not f.get("river"):
        return None
    from db.crossings import crossing_kind
    w = notes["river"]["width"] if notes and notes.get("river") else f["river"]["width"]
    k = crossing_kind(float(w), "kings" if cls == "kings" else "local")
    if k == "ferry" and f.get("kind") != "Ferry Crossing":
        # (review B4) a scene with no ferry never leaves a road ending at water: a river past the timber limit that
        # is drawn whole (a wide inland river, a mill's or a shack's meander) is bridged
        k = "stone" if cls == "kings" else "timber"
    return k


def _router(h, notes, fp_local, fences=()):
    """The router's grids: heights, what is blocked (the sea, the cliff face, pools, the building, the line of
    every fence but its gate), extra cost (the river: a ford is allowed, but dear)."""
    import shapely
    n = int(SIDE * CELL / GRID)
    centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
    BU, BV = np.meshgrid(centres, centres)
    ch = _sample(h, BU.ravel(), BV.ravel()).reshape(n, n)
    blocked = np.zeros((n, n), dtype=bool)
    extra = np.zeros((n, n))
    ii = np.clip(((BV + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
    jj = np.clip(((BU + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
    if notes.get("sea_level") is not None:
        blocked |= ch < notes["sea_level"] + 0.4
    if "face" in notes:
        blocked |= notes["face"][ii, jj]
    if "bluff_E" in notes:
        blocked |= notes["bluff_E"][ii, jj] > -4.0
    if "river" in notes:
        r = notes["river"]
        if notes.get("no_ford"):
            # (X1) a river too wide to ford is no way for a track: it bridges or ferries on a road, never wades
            blocked |= r["D"][ii, jj] < r["hw"] + 1.0
        else:
            extra += np.where(r["D"][ii, jj] < r["hw"] + 1.0, 60.0, 0.0)
    for cr in notes.get("creeks", []) + notes.get("braid_channels", []):
        extra += np.where(cr["D"][ii, jj] < cr["hw"] + 1.0, 35.0, 0.0)
    for p in notes.get("pools", []) + notes.get("lagoons", []):
        blocked |= np.hypot(BU - p["c"][0], BV - p["c"][1]) < p["r"] + 1.5
    if fp_local is not None:
        d = shapely.distance(fp_local, shapely.points(BU.ravel(), BV.ravel())).reshape(n, n)
        blocked |= d < 1.0
    for a, b in _fence_cells(fences):
        blocked[a, b] = True
    return ch, blocked, extra


def _wander(pts, key, amp, wavelength):
    """A worn line's own small wander about a routed line (a router's straight run across open ground reads
    as surveyed): offset sideways by the line's noise, none at its two ends."""
    dense = _densify(pts, 3.0)
    if len(dense) < 3:
        return list(pts)
    s = [0.0]
    for (x0, z0), (x1, z1) in zip(dense[:-1], dense[1:]):
        s.append(s[-1] + math.hypot(x1 - x0, z1 - z0))
    total = s[-1]
    wob = amp * _noise1(key, wavelength, np.array(s))
    out = [dense[0]]
    for k in range(1, len(dense) - 1):
        px, pz = dense[k + 1][0] - dense[k - 1][0], dense[k + 1][1] - dense[k - 1][1]
        ll = math.hypot(px, pz) or 1.0
        fade = float(_smooth(0.0, 10.0, min(s[k], total - s[k])))
        out.append((dense[k][0] - pz / ll * wob[k] * fade, dense[k][1] + px / ll * wob[k] * fade))
    out.append(dense[-1])
    return _simplify(_chaikin(out, 2), 0.2)


def _coast_follow(pieces, ends, h, notes, fp_local):
    """A world road the coast cut (bug 10-30: it faded out in the open, 8 m short of the edge) follows the shore
    instead, as a real road goes round a bay: two stretches of it the sea cut apart are joined by a way routed
    along the land between them, and a cut end with nothing to join runs along the shore to the map's edge, the
    way the road was heading. `ends[k]` = (piece k's start was cut, its end was). A cut end the router cannot
    take anywhere is left as it was (it peters out, client-side)."""
    pieces = [list(p) for p in pieces]
    flags = list(ends)
    ch, blocked, extra = _router(h, notes, fp_local)
    n = int(SIDE * CELL / GRID)
    centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
    BU, BV = np.meshgrid(centres, centres)
    Em = notes.get("bluff_E", notes.get("E"))
    if Em is not None:
        ii = np.clip(((BV + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
        jj = np.clip(((BU + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
        # the shore road keeps a field's width back from the edge, never on its lip
        extra = extra + np.where(Em[ii, jj] > -14.0, 6.0, 0.0)
    router = (ch, blocked, extra)
    i = 0
    while i + 1 < len(pieces):
        a, b = pieces[i], pieces[i + 1]
        if flags[i][1] and flags[i + 1][0]:
            goal = np.zeros((n, n), dtype=bool)
            goal[_cell_of(*b[0])] = True
            gap = math.hypot(b[0][0] - a[-1][0], b[0][1] - a[-1][1])
            rt = _route(router, a[-1], goal, tail=b[0])
            if rt is not None and _length(rt) < 2.5 * gap + 80.0:
                pieces[i] = a[:-1] + list(rt) + b[1:]
                flags[i] = (flags[i][0], flags[i + 1][1])
                del pieces[i + 1]
                del flags[i + 1]
                continue
        i += 1
    edge = (np.abs(BU) > HALF_MAP - GRID * 1.5) | (np.abs(BV) > HALF_MAP - GRID * 1.5)
    ang = np.degrees(np.arctan2(BU, -BV)) % 360.0
    for k in range(len(pieces)):
        for at_end in (True, False):
            if not (flags[k][1] if at_end else flags[k][0]):
                continue
            seq = pieces[k] if at_end else pieces[k][::-1]
            if len(seq) < 2:
                continue
            lx, lz = seq[-1]
            px, pz = seq[-min(len(seq), 5)]
            brg = _bearing(lx - px, lz - pz)
            dd = np.abs((ang - brg + 180.0) % 360.0 - 180.0)
            goal = edge & (dd < 80.0) & ~blocked
            if not goal.any():
                continue
            rt = _route(router, (lx, lz), goal)
            if rt is None or len(rt) < 2:
                continue
            rt = list(rt)
            # run out over the edge, as the track does
            ex, ez = rt[-1]
            qx, qz = rt[-2]
            vx, vz = ex - qx, ez - qz
            ll = math.hypot(vx, vz) or 1.0
            s = 0.0
            while abs(ex + vx / ll * s) < HALF_MAP - 0.6 and abs(ez + vz / ll * s) < HALF_MAP - 0.6 and s < 30:
                s += 1.0
            rt.append((ex + vx / ll * s, ez + vz / ll * s))
            seq = seq[:-1] + rt
            pieces[k] = seq if at_end else seq[::-1]
            flags[k] = (flags[k][0], False) if at_end else (False, flags[k][1])
    return pieces


def _route(router, start_uv, goal, tail=None, high_slope=False):
    ch, blocked, extra = router
    s = _cell_of(*start_uv)
    blocked = blocked.copy()
    blocked[s] = False
    path = _dijkstra(ch, blocked, extra, s, goal, high_slope=high_slope)
    if path is None:
        return None
    pts = [tuple(start_uv)] + [_cell_xy(a, b) for a, b in path[1:]]
    if tail is not None:
        pts.append(tuple(tail))
    pts = _chaikin(pts, 3)
    return _simplify(pts, 0.35)


def _ease_switchback_bends(pts, max_deg=33.0):
    """Ease bends along a re-routed mountain road so no 6 m chord turns by more than `max_deg` degrees:
    wide enough to pass M15 (< 60 deg over 8 m) and already below _tidy_roads' 35 deg threshold so _tidy_roads
    does not collapse switchback hairpins."""
    P = _densify(pts, 2.0)
    if len(P) < 7:
        return pts
    start_pt, end_pt = tuple(pts[0]), tuple(pts[-1])
    for _ in range(18):
        n, k = len(P), 3
        best = None
        for i in range(k, n - k):
            ax, az = P[i][0] - P[i - k][0], P[i][1] - P[i - k][1]
            bx, bz = P[i + k][0] - P[i][0], P[i + k][1] - P[i][1]
            la, lb = math.hypot(ax, az), math.hypot(bx, bz)
            if la < 1e-6 or lb < 1e-6:
                continue
            c = max(-1.0, min(1.0, (ax * bx + az * bz) / (la * lb)))
            t = math.degrees(math.acos(c))
            if best is None or t > best[0]:
                best = (t, i)
        if best is None or best[0] < max_deg:
            break
        i = best[1]
        m = 6
        a_i, b_i = max(0, i - m), min(n - 1, i + m)
        A, C, B = P[a_i], P[i], P[b_i]
        steps = max(4, int((math.hypot(C[0] - A[0], C[1] - A[1]) + math.hypot(B[0] - C[0], B[1] - C[1])) / 2.0))
        curve = []
        for s_ in range(steps + 1):
            u = s_ / steps
            curve.append(((1 - u) ** 2 * A[0] + 2 * (1 - u) * u * C[0] + u * u * B[0],
                          (1 - u) ** 2 * A[1] + 2 * (1 - u) * u * C[1] + u * u * B[1]))
        P = P[:a_i] + curve + P[b_i + 1:]
        P = _densify(P, 2.0)
    P[0] = start_pt
    P[-1] = end_pt
    return _simplify(P, 0.3)


def _reroute_steep_roads(f, h, roads, router, keep_c, keep_r, site):
    """On HIGH biomes, where a road's world polyline climbs steeper than 1 in 8 (averaged over 20 m) or crosses a
    side slope steeper than 1 in 2.5, re-route that stretch with `_route` / `_dijkstra` over a slope cost so it
    follows the contours with switchbacks while keeping its ends where they enter and leave the map."""
    if f.get("biome") not in HIGH:
        return roads
    ch, base_blocked, base_extra = router
    n = ch.shape[0]
    centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
    BU, BV = np.meshgrid(centres, centres)
    gy_r, gx_r = np.gradient(ch, GRID)
    slp_r = np.hypot(gx_r, gy_r)
    s_extra_base = base_extra + np.where(slp_r > 0.36, 150.0 * (slp_r - 0.36), 0.0)

    out_roads = []
    for r_idx, r in enumerate(roads):
        dense = _densify(r["pts"], 1.0)
        N = len(dense)
        if N < 8:
            out_roads.append(r)
            continue
        arr = np.asarray(dense, dtype=np.float64)
        y = _sample(h, arr[:, 0], arr[:, 1])
        tang = np.zeros_like(arr)
        tang[1:-1] = arr[2:] - arr[:-2]
        tang[0] = arr[1] - arr[0]
        tang[-1] = arr[-1] - arr[-2]
        t_len = np.maximum(np.hypot(tang[:, 0], tang[:, 1]), 1e-6)
        px, pz = -tang[:, 1] / t_len, tang[:, 0] / t_len
        yl = _sample(h, arr[:, 0] + px * 2.5, arr[:, 1] + pz * 2.5)
        yr = _sample(h, arr[:, 0] - px * 2.5, arr[:, 1] - pz * 2.5)
        side_s = np.abs(yl - yr) / 5.0

        bad = side_s > (1.0 / 2.5)
        for k in range(N):
            k2 = min(N - 1, k + 20)
            if k2 - k >= 8:
                if abs(float(y[k2] - y[k])) / float(k2 - k) > (1.0 / 8.0):
                    bad[k:k2 + 1] = True
        if not bad.any():
            out_roads.append(r)
            continue

        # Merge contiguous bad stretches (expanded by 16 m each side so transitions are smooth).
        spans = []
        i = 0
        while i < N:
            if not bad[i]:
                i += 1
                continue
            j = i
            while j < N and bad[j]:
                j += 1
            s0 = max(0, i - 16)
            s1 = min(N - 1, j + 16)
            if spans and s0 <= spans[-1][1] + 24:
                spans[-1] = (spans[-1][0], s1)
            else:
                spans.append((s0, s1))
            i = j

        s_blocked = base_blocked.copy()
        if keep_c is not None and not r.get("track"):
            s_blocked |= np.hypot(BU - keep_c[0], BV - keep_c[1]) < keep_r
        if site is not None:
            s_blocked |= np.hypot(BU, BV) < float(site["clear_r"]) + r["w"] * 0.5 + 1.5
        s_router = (ch, s_blocked, s_extra_base)

        rebuilt = []
        cursor = 0
        for s0, s1 in spans:
            if s0 > cursor:
                rebuilt.extend(dense[cursor:s0 + 1])
            A = dense[s0]
            B = dense[s1]
            yA, yB = float(y[s0]), float(y[s1])
            dy = abs(yB - yA)
            chord = math.hypot(B[0] - A[0], B[1] - A[1])
            L_need = max(chord, dy / 0.088)
            waypoints = [A]
            if L_need > chord * 1.03 and chord >= 16.0:
                lat_total = math.sqrt(max(0.0, L_need * L_need - chord * chord))
                n_legs = max(2, min(6, 1 + int(math.ceil(lat_total / 135.0))))
                dx = (B[0] - A[0]) / max(chord, 1e-6)
                dz = (B[1] - A[1]) / max(chord, 1e-6)
                nx, nz = -dz, dx
                lat_want = min(105.0, max(28.0, lat_total / (2.0 * (n_legs - 1))))
                mx, mz = 0.5 * (A[0] + B[0]), 0.5 * (A[1] + B[1])
                s_init = 1.0 if (mx * nx + mz * nz) <= 0.0 else -1.0
                for m_leg in range(1, n_legs):
                    t_m = (2 * m_leg - 1) / (2.0 * (n_legs - 1))
                    bx = A[0] + (B[0] - A[0]) * t_m
                    bz = A[1] + (B[1] - A[1]) * t_m
                    y_want = yA + (yB - yA) * t_m
                    side = s_init if (m_leg % 2 == 1) else -s_init
                    best_wp = None
                    for sc in (1.0, 0.85, 1.15, 0.65, -0.75, 0.45):
                        off = side * lat_want * sc
                        wx = max(-HALF_MAP + 20.0, min(HALF_MAP - 20.0, bx + nx * off))
                        wz = max(-HALF_MAP + 20.0, min(HALF_MAP - 20.0, bz + nz * off))
                        ca, cb = _cell_of(wx, wz)
                        if s_blocked[ca, cb]:
                            continue
                        yw = float(ch[ca, cb])
                        err = abs(yw - y_want) + 0.08 * abs(abs(off) - lat_want)
                        if best_wp is None or err < best_wp[0]:
                            best_wp = (err, (wx, wz))
                    if best_wp is not None:
                        waypoints.append(best_wp[1])
            waypoints.append(B)

            seg_pts = [A]
            for wp_a, wp_b in zip(waypoints[:-1], waypoints[1:]):
                goal = np.zeros((n, n), dtype=bool)
                ga, gb = _cell_of(*wp_b)
                goal[ga, gb] = True
                leg = _route(s_router, wp_a, goal, tail=wp_b, high_slope=True)
                if leg is not None and len(leg) >= 2:
                    seg_pts.extend(leg[1:])
                else:
                    seg_pts.append(wp_b)
            seg_pts[0] = A
            seg_pts[-1] = B
            if rebuilt:
                rebuilt.extend(seg_pts[1:])
            else:
                rebuilt.extend(seg_pts)
            cursor = s1
        if cursor < N - 1:
            rebuilt.extend(dense[cursor + 1:])
        rebuilt[0] = r["pts"][0]
        rebuilt[-1] = r["pts"][-1]
        eased = _ease_switchback_bends(rebuilt, max_deg=33.0)
        out_roads.append(dict(r, pts=eased))
    return out_roads


def _grade_high_roads(f, h, roads, U, V):
    """Ease a hillside terrace under each road on a HIGH biome so the terrain corridor along the road has longitudinal
    grade <= 1 in 7.5 over every 20 m and gentle cross-slope before `_stamp` cuts and fills within [-2.5, +2.0] m."""
    from scipy.ndimage import gaussian_filter1d
    from scipy.spatial import cKDTree
    if f.get("biome") not in HIGH or not roads:
        return h
    R = np.hypot(U, V)
    pts_all, tgt_all, hw_all = [], [], []
    order = sorted(range(len(roads)), key=lambda k: (bool(roads[k].get("track")), k))
    max_g = 0.130
    for idx_r in order:
        r = roads[idx_r]
        dense = _densify(r["pts"], 1.0)
        if len(dense) < 2:
            continue
        arr = np.asarray(dense, dtype=np.float64)
        g = _sample(h, arr[:, 0], arr[:, 1]).astype(np.float64)
        g = gaussian_filter1d(g, sigma=6.0 if r["cls"] != "track" else 4.0, mode="nearest")
        r_dist = np.hypot(arr[:, 0], arr[:, 1])
        in_sh = r_dist <= 35.0
        if in_sh.any():
            g[in_sh] = np.clip(g[in_sh], -1.05, 1.05)
        if f.get("site") is None and (r_dist <= 4.5).any():
            g[r_dist <= 4.5] = 0.0
        k0 = int(np.argmin(r_dist))
        if r.get("track") and pts_all:
            P_prev = np.concatenate(pts_all)
            T_prev = np.concatenate(tgt_all)
            d0 = np.hypot(P_prev[:, 0] - arr[0, 0], P_prev[:, 1] - arr[0, 1])
            d1 = np.hypot(P_prev[:, 0] - arr[-1, 0], P_prev[:, 1] - arr[-1, 1])
            if float(d1.min()) < float(d0.min()) and float(d1.min()) < 6.0:
                k0 = len(arr) - 1
                g[k0] = float(T_prev[int(np.argmin(d1))])
            elif float(d0.min()) < 6.0:
                k0 = 0
                g[k0] = float(T_prev[int(np.argmin(d0))])
        for k in range(k0 + 1, len(arr)):
            ds = math.hypot(arr[k, 0] - arr[k - 1, 0], arr[k, 1] - arr[k - 1, 1])
            g[k] = min(float(g[k]), float(g[k - 1]) + max_g * ds)
            g[k] = max(float(g[k]), float(g[k - 1]) - max_g * ds)
        for k in range(k0 - 1, -1, -1):
            ds = math.hypot(arr[k + 1, 0] - arr[k, 0], arr[k + 1, 1] - arr[k, 1])
            g[k] = min(float(g[k]), float(g[k + 1]) + max_g * ds)
            g[k] = max(float(g[k]), float(g[k + 1]) - max_g * ds)
        g = gaussian_filter1d(g, sigma=3.0, mode="nearest")
        if f.get("site") is None and (r_dist <= 4.5).any():
            g[r_dist <= 4.5] = 0.0
        for k in range(k0 + 1, len(arr)):
            ds = math.hypot(arr[k, 0] - arr[k - 1, 0], arr[k, 1] - arr[k - 1, 1])
            g[k] = min(float(g[k]), float(g[k - 1]) + max_g * ds)
            g[k] = max(float(g[k]), float(g[k - 1]) - max_g * ds)
        for k in range(k0 - 1, -1, -1):
            ds = math.hypot(arr[k + 1, 0] - arr[k, 0], arr[k + 1, 1] - arr[k, 1])
            g[k] = min(float(g[k]), float(g[k + 1]) + max_g * ds)
            g[k] = max(float(g[k]), float(g[k + 1]) - max_g * ds)
        pts_all.append(arr)
        tgt_all.append(g)
        hw_all.append(np.full(len(arr), r["w"] / 2.0))
    if not pts_all:
        return h
    P = np.concatenate(pts_all)
    T = np.concatenate(tgt_all)
    W = np.concatenate(hw_all)
    tree = cKDTree(P)
    cells = np.stack([U.ravel(), V.ravel()], axis=1)
    d, idx = tree.query(cells, k=1, distance_upper_bound=float(W.max()) + 26.0)
    hit = np.isfinite(d)
    out = h.ravel().copy()
    ii = idx[hit]
    w = 1.0 - _smooth(W[ii] + 4.5, W[ii] + 24.0, d[hit])
    if f.get("site") is not None:
        pad_r = float(f["site"]["pad_r"])
        r_hit = R.ravel()[hit]
        w = w * _smooth(pad_r + 18.0, pad_r + 26.0, r_hit)
    out[hit] = out[hit] * (1.0 - w) + T[ii] * w
    out = out.reshape(h.shape)
    out = _fill_deep_hollows(out, max_depth=5.0)
    w_in = 1.0 - _smooth(35.0, 44.0, R)
    out = out * (1.0 - w_in) + np.clip(out, -1.35, 1.35) * w_in
    return out


def _one_corridor(roads):
    """Roads that share a corridor (the network's polylines from one point to two places often run together
    for their first miles) are drawn ONCE: the King's roads and the longest first, and every later road keeps
    only the stretches that leave the ones kept (each stretch one point into the corridor, so it joins)."""
    import shapely
    from shapely.geometry import MultiLineString
    order = sorted(range(len(roads)), key=lambda k: (roads[k]["cls"] != "kings", -_length(roads[k]["pts"]), k))
    kept = []
    for k in order:
        r = roads[k]
        if not kept:
            kept.append(r)
            continue
        dense = _densify(r["pts"], 2.0)
        arr = np.asarray(dense)
        net = MultiLineString([q["pts"] for q in kept])
        near = shapely.distance(net, shapely.points(arr[:, 0], arr[:, 1])) < 2.5
        if not near.any():
            kept.append(r)
            continue
        i, n = 0, len(dense)
        while i < n:
            if near[i]:
                i += 1
                continue
            j = i
            while j < n and not near[j]:
                j += 1
            run = dense[max(0, i - 1):min(n, j + 1)]
            if _length(run) >= 12.0:
                kept.append(dict(r, pts=_simplify(run, 0.3)))
            i = j
    return kept


def _roads_and_track(conn, f, h, notes, fp_local, hidden=None):
    """(roads, paths, arrivals): the world's roads clipped to the map (through roads joined), the landmark's
    TRACK to the nearest road, and the worn paths."""
    if hidden is None:
        hidden = f.get("_hidden")
    cx, cz = f["center"]
    lm = f["landmark"]
    site = f.get("site")
    roads_raw = _local_roads(conn, f, hidden=hidden)
    notes["no_ford"] = _river_kind(f, "local", notes) not in (None, "ford")     # (X1) the router's river (_router)
    keep_c, keep_r = None, None
    if lm:
        bc = (lm["centre"][0] - cx, lm["centre"][1] - cz)
        keep_c = bc
        keep_r = max(math.hypot(x - cx - bc[0], z - cz - bc[1]) for x, z in lm["footprint"]) + 12.0
    witch_pool = None
    if lm and f.get("kind") == "Swamp Witch's Hut":
        pr_w = round(10.5 + 2.5 * _unit(f"{f['key']}|witch_pool|r"), 2)
        ddx_w, ddz_w = lm["door_dir"]
        witch_pool = ((pr_w + 5.4) * ddx_w, (pr_w + 5.4) * ddz_w, pr_w)
    roads = []
    for r in roads_raw:
        pts = r["pts"]
        if keep_c is not None:
            pts = _keep_out(pts, keep_c, keep_r)
        if witch_pool is not None:
            pts = _keep_out(pts, (witch_pool[0], witch_pool[1]), witch_pool[2] + 5.0)
        pieces = _clip_lines(pts)
        if notes.get("E") is not None:
            # never into the sea, nor over the cliff (or strand_bluff edge): cut the pieces 8 m landward of the edge
            nx, nz = notes["coast_dir"]
            Em = notes.get("bluff_E", notes["E"])
            cut = []
            ends = []          # per piece of `cut`: (its start was cut by the coast, its end was)
            for pc in pieces:
                cur = []
                lost = False   # a stretch before `cur` went over the edge
                for x, z in _densify(pc, 3.0):
                    e = float(Em[min(SIDE - 1, max(0, int(z + HALF_MAP))), min(SIDE - 1, max(0, int(x + HALF_MAP)))])
                    if e < -8.0:
                        cur.append((x, z))
                    else:
                        if len(cur) >= 2:
                            cut.append(cur)
                            ends.append((lost, True))
                        cur = []
                        lost = True
                if len(cur) >= 2:
                    cut.append(cur)
                    ends.append((lost, False))
            if any(a or b for a, b in ends):
                cut = _coast_follow(cut, ends, h, notes, fp_local)
            pieces = cut
        if "river" in notes and ((lm and f.get("kind") == "Ferry Crossing")
                                 or _river_kind(f, r["cls"], notes) == "ferry"):
            rv = notes["river"]
            cut = []
            for pc in pieces:
                cur = []
                for x, z in _densify(pc, 3.0):
                    d_rv = float(rv["D"][min(SIDE - 1, max(0, int(z + HALF_MAP))),
                                         min(SIDE - 1, max(0, int(x + HALF_MAP)))])
                    if d_rv >= rv["hw"] + 3.0:
                        cur.append((x, z))
                    elif len(cur) >= 2:
                        cut.append(cur)
                        cur = []
                    else:
                        cur = []
                if len(cur) >= 2:
                    cut.append(cur)
            pieces = cut
        for pc in pieces:
            if _length(pc) >= 12.0:
                roads.append({"cls": r["cls"], "w": r["w"], "pts": _simplify(pc, 0.3), "a": r["a"], "b": r["b"]})
    roads = _one_corridor(roads)
    # THROUGH ROADS RUN THROUGH: two branches meeting at the centre (the point) are one road
    at_c = [k for k, r in enumerate(roads) if math.hypot(*r["pts"][0]) < 3.0 or math.hypot(*r["pts"][-1]) < 3.0]
    joined = set()
    if len(at_c) >= 2 and f.get("kind") != "Ferry Crossing":
        def outward(r):
            p = r["pts"] if math.hypot(*r["pts"][0]) < 3.0 else list(reversed(r["pts"]))
            q = p[min(len(p) - 1, 6)]
            return p, _bearing(q[0], q[1])
        best = None
        for x in range(len(at_c)):
            for y in range(x + 1, len(at_c)):
                bx, by = outward(roads[at_c[x]])[1], outward(roads[at_c[y]])[1]
                dd = abs((bx - by + 180.0) % 360.0 - 180.0)
                if best is None or dd > best[0]:
                    best = (dd, at_c[x], at_c[y])
        if best is not None and best[0] > 90.0:
            p1, _b1 = outward(roads[best[1]])
            p2, _b2 = outward(roads[best[2]])
            cls = "kings" if "kings" in (roads[best[1]]["cls"], roads[best[2]]["cls"]) else "local"
            through = {"cls": cls, "w": ROAD_W[cls], "pts": list(reversed(p1)) + p2[1:],
                       "a": roads[best[1]]["b"], "b": roads[best[2]]["b"], "through": True}
            joined = {best[1], best[2]}
            roads = [r for k, r in enumerate(roads) if k not in joined] + [through]
    paths = []
    # the landmark's fences and walls are walls to the router too: the track leaves the yard by its gate
    fences = _fences_local(lm, cx, cz)
    router = _router(h, notes, fp_local, fences)
    if lm:
        door = (lm["door"][0] - cx, lm["door"][1] - cz)
        ddx, ddz = lm["door_dir"]
        jblock = next((b for b in lm["massing"] if b.get("shape") in ("jetty", "slip")), None)
        j_foot = ((jblock["x"] - cx - ddx * jblock["d"] * 0.5, jblock["z"] - cz - ddz * jblock["d"] * 0.5)
                  if jblock is not None else None)
        ablock = next((b for b in lm["massing"] if b.get("shape") == "adit"), None)
        a_mouth = (ablock["x"] - cx, ablock["z"] - cz) if ablock is not None else None
        n = int(SIDE * CELL / GRID)
        centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
        BU, BV = np.meshgrid(centres, centres)
        if f.get("kind") == "Smuggler's Cove" and notes.get("cove_top") is not None:
            start = notes["cove_top"]
        elif f.get("kind") == "Swamp Witch's Hut":
            if witch_pool is not None:
                r_blk = router[1] | (np.hypot(BU - witch_pool[0], BV - witch_pool[1]) < witch_pool[2] + 4.0)
                router = (router[0], r_blk, router[2])
            start = (ddx * 0.5 - ddz * 7.0, ddz * 0.5 + ddx * 7.0)
        elif f.get("kind") in ("Ferry Crossing", "Fishing Shack") and j_foot is not None:
            start = j_foot
            ii = np.clip(((BV + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
            jj = np.clip(((BU + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
            r_blk = router[1].copy()
            if "river" in notes:
                rv = notes["river"]
                r_blk |= rv["D"][ii, jj] < rv["hw"] + 1.5
            if "E" in notes:
                r_blk |= notes["E"][ii, jj] > -2.0
            router = (router[0], r_blk, router[2])
        elif f.get("kind") == "Mine Shaft" and a_mouth is not None:
            start = (a_mouth[0] + ddx * 3.0, a_mouth[1] + ddz * 3.0)
        elif f.get("kind") == "Bandit Hideout":
            # Exit the hollow straight through the palisade gate and inner rim wall before turning,
            # so the sunken lane's bank never grazes the hollow corner.
            cand = (door[0] + ddx * 16.0, door[1] + ddz * 16.0)
            start = cand if not router[1][_cell_of(*cand)] else (ddx * 6.0, ddz * 6.0)
        else:
            start = (ddx * 6.0, ddz * 6.0)
        goal = np.zeros((n, n), dtype=bool)
        tail = None
        goal_roads = roads
        if f.get("kind") == "Ferry Crossing" and "river" in notes and roads:
            rv = notes["river"]
            near_lim = f["river"]["dist"] - rv["hw"] - 1.0
            goal_roads = [r for r in roads if any(x * ddx + z * ddz < near_lim for x, z in r["pts"])]
        if goal_roads:
            for r in goal_roads:
                for x, z in _densify(r["pts"], 2.0):
                    if f.get("kind") == "Ferry Crossing" and "river" in notes:
                        if x * ddx + z * ddz >= f["river"]["dist"] - notes["river"]["hw"] - 1.0:
                            continue
                    goal[_cell_of(x, z)] = True
        if not goal.any():
            hit = nearest_road(conn, *f["world"], hidden=hidden)
            if hit is not None and f.get("kind") != "Ferry Crossing":
                qx, qy = hit[1]
                brg = _bearing(qx - f["world"][0], qy - f["world"][1])
            else:
                brg = _bearing(-ddx, -ddz) if f.get("kind") in WATER_DOOR_KINDS else _bearing(ddx, ddz)
            edge = (np.abs(BU) > HALF_MAP - GRID * 1.5) | (np.abs(BV) > HALF_MAP - GRID * 1.5)
            if f.get("kind") == "Ferry Crossing" and "river" in notes:
                edge = edge & ((BU * ddx + BV * ddz) < f["river"]["dist"] - notes["river"]["hw"] - 2.0)
            ang = np.degrees(np.arctan2(BU, -BV)) % 360.0
            dd = np.abs((ang - brg + 180.0) % 360.0 - 180.0)
            goal = edge & (dd < 24.0) & ~router[1]
            if not goal.any():
                goal = edge & ~router[1]
        pts = _route(router, start, goal)
        if pts is None and not goal_roads:
            # The bearing's edge may lie across a river that walls this bank off: the track then runs out to
            # any edge this bank can reach (a landmark's track must exist so its jetty foot has a way in).
            edge_any = (np.abs(BU) > HALF_MAP - GRID * 1.5) | (np.abs(BV) > HALF_MAP - GRID * 1.5)
            goal = edge_any & ~router[1]
            pts = _route(router, start, goal)
        if pts is None and fences:
            # a yard whose gate the walk cannot reach (a gate against a slope, the sea): the old way, straight
            # out; the fence then opens where the track crosses it (wild/works.ts)
            r_open = router[1].copy()
            for a_c, b_c in _fence_cells(fences):
                r_open[a_c, b_c] = False
            pts = _route((router[0], r_open, router[2]), start, goal)
        if pts is not None:
            if goal_roads:
                # finish ON the road: the nearest point of the road the walk reached
                from shapely.geometry import LineString, Point
                end = Point(pts[-1])
                best = min((LineString(r["pts"]) for r in goal_roads), key=lambda g: g.distance(end))
                q = best.interpolate(best.project(end))
                pts = pts[:-1] + [(float(q.x), float(q.y))]
            else:
                # run out to the map's edge
                lx, lz = pts[-1]
                px_, pz_ = pts[-2] if len(pts) > 1 else (0.0, 0.0)
                vx, vz = lx - px_, lz - pz_
                ll = math.hypot(vx, vz) or 1.0
                k = 0.0
                while abs(lx + vx / ll * k) < HALF_MAP - 0.6 and abs(lz + vz / ll * k) < HALF_MAP - 0.6 and k < 30:
                    k += 1.0
                pts = pts + [(lx + vx / ll * k, lz + vz / ll * k)]
            if f.get("kind") in ("Ferry Crossing", "Fishing Shack") and j_foot is not None:
                pts[0] = j_foot
            elif f.get("kind") == "Mine Shaft" and a_mouth is not None:
                pts[0] = a_mouth
            elif f.get("kind") == "Bandit Hideout" and len(pts) >= 2:
                pts[0] = start
            track = {"cls": "track", "w": ROAD_W["track"], "pts": pts, "a": None, "b": None, "track": True}
            roads.append(track)
        if (f.get("kind") == "Ferry Crossing" and "river" in notes and int(f.get("crossing_rule") or 0) >= 2
                and any(b.get("shape") == "raft" for b in lm["massing"])):
            # (PLAN_CT2 X3 follow-up; user 11-18: "no road on the far side?") a ferry runs between two landings and a
            # road leaves each: where no road of the county reaches the far one, a track runs from it to the map's edge
            rv = notes["river"]
            rb = next(b for b in lm["massing"] if b.get("shape") == "raft")
            fu, fv = rb["x"] - cx, rb["z"] - cz
            s_far = f["river"]["dist"] + rv["hw"] + 3.0
            kf = s_far - (fu * ddx + fv * ddz)

            def _wet_at(x_, z_):
                d_ = float(rv["D"][min(SIDE - 1, max(0, int(z_ + HALF_MAP))), min(SIDE - 1, max(0, int(x_ + HALF_MAP)))])
                return d_ < rv["hw"] + 3.0 or any(math.hypot(x_ - p_["c"][0], z_ - p_["c"][1]) < p_["r"] + 3.0
                                                   for p_ in notes.get("lagoons", []))
            for _ in range(160):         # the river bends and a lagoon lies on the far bank: walk on to dry ground
                if not _wet_at(fu + kf * ddx, fv + kf * ddz):
                    break
                kf += 0.5
            far = (fu + kf * ddx, fv + kf * ddz)
            far_roads = [r for r in roads if r["cls"] != "track" and any(x * ddx + z * ddz > s_far - 2.0 for x, z in r["pts"])]
            if (abs(far[0]) < HALF_MAP - 12 and abs(far[1]) < HALF_MAP - 12
                    and not any(min(math.hypot(p[0] - far[0], p[1] - far[1]) for p in r["pts"]) < 4.0 for r in roads)):
                edge_f = (np.abs(BU) > HALF_MAP - GRID * 1.5) | (np.abs(BV) > HALF_MAP - GRID * 1.5)
                edge_f = edge_f & ((BU * ddx + BV * ddz) > s_far)
                goal_f = np.zeros_like(edge_f)
                for r in far_roads:          # a county road already on this bank: a short spur to it, not a second track
                    for x, z in _densify(r["pts"], 2.0):
                        if x * ddx + z * ddz > s_far - 2.0:
                            goal_f[_cell_of(x, z)] = True
                goal_f &= ~router[1]
                if not goal_f.any():
                    ang_f = np.degrees(np.arctan2(BU - far[0], -(BV - far[1]))) % 360.0     # from the landing, not the centre
                    dd_f = np.abs((ang_f - _bearing(ddx, ddz) + 180.0) % 360.0 - 180.0)
                    goal_f = edge_f & (dd_f < 40.0) & ~router[1]
                    if not goal_f.any():
                        goal_f = edge_f & ~router[1]
                    far_roads = []
                pf = _route(router, far, goal_f) if goal_f.any() else None
                if pf is not None and len(pf) >= 2 and far_roads:
                    from shapely.geometry import LineString, Point
                    end = Point(pf[-1])
                    best = min((LineString(r["pts"]) for r in far_roads), key=lambda g: g.distance(end))
                    q = best.interpolate(best.project(end))
                    roads.append({"cls": "track", "w": ROAD_W["track"], "pts": pf[:-1] + [(float(q.x), float(q.y))],
                                  "a": None, "b": None, "track": True})
                elif pf is not None and len(pf) >= 2:
                    lx, lz = pf[-1]
                    px_, pz_ = pf[-2]
                    vx, vz = lx - px_, lz - pz_
                    ll = math.hypot(vx, vz) or 1.0
                    k = 0.0
                    while abs(lx + vx / ll * k) < HALF_MAP - 0.6 and abs(lz + vz / ll * k) < HALF_MAP - 0.6 and k < 30:
                        k += 1.0
                    roads.append({"cls": "track", "w": ROAD_W["track"], "pts": pf + [(lx + vx / ll * k, lz + vz / ll * k)],
                                  "a": None, "b": None, "track": True})
        if f.get("kind") == "Smuggler's Cove" and notes.get("cove_path"):
            paths.append({"w": PATH_W, "pts": list(notes["cove_path"]), "to": "cove"})
        elif f.get("kind") == "Swamp Witch's Hut" and j_foot is not None:
            paths.append({"w": PATH_W, "pts": [door, j_foot, start], "to": "track"})
        elif f.get("kind") == "Mine Shaft" and a_mouth is not None:
            paths.append({"w": PATH_W, "pts": [door, a_mouth], "to": "track"})
        else:
            paths.append({"w": PATH_W, "pts": [door, start], "to": "track"})
        trail = lm.get("trail")
        if f["kind"] == "Lighthouse" and notes.get("cliff_line"):
            # the keeper's path to the cliff top: the edge nearest the tower, four metres back
            nx, nz = notes["coast_dir"]
            cl = [(x, z) for x, z in notes["cliff_line"] if abs(x) < HALF_MAP - 10 and abs(z) < HALF_MAP - 10]
            if cl:
                q = min(cl, key=lambda p: math.hypot(p[0] - door[0], p[1] - door[1]))
                trail = (q[0] - nx * 4.0 + cx, q[1] - nz * 4.0 + cz)
        if trail is not None:
            tu, tv = trail[0] - cx, trail[1] - cz
            tu = max(-HALF_MAP + 8, min(HALF_MAP - 8, tu))
            tv = max(-HALF_MAP + 8, min(HALF_MAP - 8, tv))
            g2 = np.zeros_like(router[1])
            g2[_cell_of(tu, tv)] = True
            tp = _route(router, start, g2, tail=(tu, tv))
            if tp is not None:
                paths.append({"w": PATH_W, "pts": tp, "to": "trail"})
    elif site is not None:
        # THE SET-PIECE NEVER SITS ON THE ROAD: push every road and path out of the disc about (0,0)
        # of radius site["clear_r"] + half width + 1.5 m; a road that ended at the centre ends on the rim,
        # and the track/worn path to the site ends on the rim too.
        clear_r = float(site["clear_r"])
        # First SHIFT the junction aside, not push the roads out radially (a radial push turned every
        # crossroads into a ring road round the set-piece, census S1-r1): the roads' meeting point moves to J,
        # across from the widest gap between the arms, and the land about it follows with a smooth falloff,
        # so the roads bend gently past the site. The keep-out after it only trims what is left.
        _site_shift(roads, paths, clear_r)
        for r in roads:
            r_rad = clear_r + r["w"] * 0.5 + 1.5
            r["pts"] = _keep_out(r["pts"], (0.0, 0.0), r_rad)
        r_track = clear_r + ROAD_W["track"] * 0.5 + 1.5
        has_rim_end = any(
            min(math.hypot(*r["pts"][0]), math.hypot(*r["pts"][-1])) <= clear_r + 16.0
            for r in roads if r.get("pts")
        )
        # a road already passing near the site needs no track (the worn path's spur joins them; an arc of
        # track on the rim drew a small loop at the lord's feet, bench S1-r3)
        if not has_rim_end and roads:
            has_rim_end = min(math.hypot(*q) for r in roads for q in _densify(r["pts"], 2.0)) <= r_track + 20.0
        if not has_rim_end:
            if roads:
                all_pts = [q for r in roads for q in _densify(r["pts"], 2.0)]
                near_q = min(all_pts, key=lambda q: math.hypot(*q))
                dq = math.hypot(*near_q)
                th = math.atan2(near_q[1], near_q[0]) if dq > 1e-3 else 0.0
                start = (r_track * math.cos(th), r_track * math.sin(th))
                if dq <= r_track + 6.0:
                    dth = 10.0 / max(r_track, 10.0)
                    t_pts = [
                        (r_track * math.cos(th + dth * k / 4.0), r_track * math.sin(th + dth * k / 4.0))
                        for k in range(5)
                    ]
                else:
                    n = int(SIDE * CELL / GRID)
                    centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
                    BU, BV = np.meshgrid(centres, centres)
                    s_blocked = router[1] | (np.hypot(BU, BV) < r_track)
                    goal = np.zeros((n, n), dtype=bool)
                    for r in roads:
                        for x, z in _densify(r["pts"], 2.0):
                            goal[_cell_of(x, z)] = True
                    routed = _route((router[0], s_blocked, router[2]), start, goal)
                    if routed is not None and len(routed) >= 2:
                        from shapely.geometry import LineString, Point
                        end = Point(routed[-1])
                        best_ln = min((LineString(r["pts"]) for r in roads), key=lambda g: g.distance(end))
                        q_on = best_ln.interpolate(best_ln.project(end))
                        t_pts = routed[:-1] + [(float(q_on.x), float(q_on.y))]
                    else:
                        t_pts = [start, near_q]
                t_pts = _keep_out(t_pts, (0.0, 0.0), r_track)
                roads.append({"cls": "track", "w": ROAD_W["track"], "pts": t_pts, "a": None, "b": None, "track": True})
            else:
                if notes.get("coast_dir") is not None:
                    cnx, cnz = notes["coast_dir"]
                    th = math.atan2(-cnz, -cnx)
                else:
                    th = 0.0
                start = (r_track * math.cos(th), r_track * math.sin(th))
                n = int(SIDE * CELL / GRID)
                centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
                BU, BV = np.meshgrid(centres, centres)
                s_blocked = router[1] | (np.hypot(BU, BV) < r_track)
                edge = (np.abs(BU) > HALF_MAP - GRID * 1.5) | (np.abs(BV) > HALF_MAP - GRID * 1.5)
                goal = edge & ~s_blocked
                routed = _route((router[0], s_blocked, router[2]), start, goal) if goal.any() else None
                if routed is None or len(routed) < 2:
                    routed = [start, ((HALF_MAP - 2.0) * math.cos(th), (HALF_MAP - 2.0) * math.sin(th))]
                t_pts = _keep_out(routed, (0.0, 0.0), r_track)
                roads.append({"cls": "track", "w": ROAD_W["track"], "pts": t_pts, "a": None, "b": None, "track": True})
        # the worn path: from the nearest point of any road straight to the site's rim (none when the road
        # already runs along the rim)
        r_path = clear_r + PATH_W * 0.5 + 1.5
        near = [q for r in roads for q in _densify(r["pts"], 2.0)]
        if near:
            q = min(near, key=lambda q: math.hypot(*q))
            dq = math.hypot(*q)
            if dq > r_path + 3.0:
                rim = (q[0] / dq * r_path, q[1] / dq * r_path)
                paths.append({"w": PATH_W, "pts": [(float(q[0]), float(q[1])), rim], "to": "site"})
        for p in paths:
            p["pts"] = _keep_out(p["pts"], (0.0, 0.0), clear_r + p["w"] * 0.5 + 1.5)
    if not lm and site is None and notes.get("E") is not None and roads and not joined:
        # A ROAD TO THE SHORE ENDS AT THE SHORE (bug 10-30): a coast point a world road ends at was a road that
        # stopped dead in the open grass at the map's middle. The road ends here because people come here for
        # the sea: a worn path leads on from its end down to the water's edge (or the cliff top), so the road
        # peters out into that path (wild/groundField) instead of into nothing.
        ends_here = [r for r in roads if math.hypot(*r["pts"][0]) < 3.0 or math.hypot(*r["pts"][-1]) < 3.0]
        if len(ends_here) == 1:
            Em = notes.get("bluff_E", notes["E"])
            n = int(SIDE * CELL / GRID)
            centres = (np.arange(n) + 0.5) * GRID - HALF_MAP
            BU, BV = np.meshgrid(centres, centres)
            ii = np.clip(((BV + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
            jj = np.clip(((BU + HALF_MAP) / CELL).astype(int), 0, SIDE - 1)
            e_at = Em[ii, jj]
            goal = (e_at > -9.0) & (e_at < -4.5) & ~router[1] & (np.abs(BU) < HALF_MAP - 12) & (np.abs(BV) < HALF_MAP - 12)
            if goal.any():
                sp = _route(router, (0.0, 0.0), goal)
                if sp is not None and len(sp) >= 2 and 12.0 < _length(sp) < 260.0:
                    paths.append({"w": PATH_W, "pts": _wander(sp, f"{f['point']}|shore", 4.0, 55.0), "to": "shore"})
    if f.get("biome") in HIGH:
        roads = _reroute_steep_roads(f, h, roads, router, keep_c, keep_r, site)
    roads = _tidy_roads(roads, notes, keep_c, keep_r, site, join=f.get("kind") != "Ferry Crossing")
    for p in paths:
        p["pts"] = [(round(x, 2), round(z, 2)) for x, z in p["pts"]]
    for r in roads:
        r["pts"] = [(round(x, 2), round(z, 2)) for x, z in r["pts"]]
    # ARRIVALS (an addition): where each road and the track come in -- walking in from its end on the map's
    # edge until 45 m from the centre (or its nearest point to it)
    arrivals = []
    for r in roads:
        p = r["pts"]
        for end, seq in ((p[0], p), (p[-1], list(reversed(p)))):
            if max(abs(end[0]), abs(end[1])) < HALF_MAP - 3.0:
                continue
            dense = _densify(seq, 2.0)
            at = min(dense, key=lambda q: math.hypot(*q))
            for q in dense:
                if math.hypot(*q) <= 45.0:
                    at = q
                    break
            if any(math.hypot(at[0] + cx - q["at"][0], at[1] + cz - q["at"][1]) < 6.0 for q in arrivals):
                continue          # two roads sharing one corridor come in as one
            arrivals.append({"cls": r["cls"], "bearing_deg": round(_bearing(end[0], end[1]), 1),
                             "at": [round(at[0] + cx, 2), round(at[1] + cz, 2)]})
    return roads, paths, arrivals


def _stamp(h, roads):
    """Flatten the beds across: every cell within a road's half width takes the height of the road's smoothed
    profile at its NEAREST point (clamped to at most 2.5 m cut into the ground or 2.0 m fill above it), so the
    bed is level across its width and eases to the ground within 3 m of its edge."""
    from scipy.ndimage import gaussian_filter1d
    from scipy.spatial import cKDTree
    pts, tgt, hw = [], [], []
    for r in roads:
        dense = _densify(r["pts"], 1.0)
        if len(dense) < 2:
            continue
        arr = np.asarray(dense, dtype=np.float64)
        hw_r = float(r["w"]) / 2.0
        g0 = _sample(h, arr[:, 0], arr[:, 1]).astype(np.float64)
        tang = np.zeros_like(arr)
        tang[:-1] = arr[1:] - arr[:-1]
        tang[-1] = tang[-2]
        tlen = np.maximum(np.hypot(tang[:, 0], tang[:, 1]), 1e-6)
        nx, nz = -tang[:, 1] / tlen, tang[:, 0] / tlen
        g_l = _sample(h, arr[:, 0] + nx * hw_r, arr[:, 1] + nz * hw_r).astype(np.float64)
        g_r = _sample(h, arr[:, 0] - nx * hw_r, arr[:, 1] - nz * hw_r).astype(np.float64)
        g_min = gaussian_filter1d(np.minimum(g0, np.minimum(g_l, g_r)), sigma=2.0, mode="nearest")
        g_max = gaussian_filter1d(np.maximum(g0, np.maximum(g_l, g_r)), sigma=2.0, mode="nearest")
        prof = gaussian_filter1d(g0, sigma=6.0 if r["cls"] != "track" else 4.0, mode="nearest")
        lo_p = np.maximum(g0 - 2.5, g_max - 2.45)
        hi_p = np.minimum(g0 + 2.0, g_min + 1.95)
        mid_p = np.clip(g0, g_max - 2.45, g_min + 1.95)
        prof = np.where(lo_p <= hi_p, np.clip(prof, lo_p, hi_p), mid_p)
        prof = np.clip(prof, g0 - 2.5, g0 + 2.0)
        r["profile"] = prof
        r["dense"] = arr
        pts.append(arr)
        tgt.append(prof)
        hw.append(np.full(len(arr), hw_r))
    if not pts:
        return h
    P = np.concatenate(pts)
    T = np.concatenate(tgt)
    W = np.concatenate(hw)
    tree = cKDTree(P)
    U, V = _grid()
    cells = np.stack([U.ravel(), V.ravel()], axis=1)
    d, idx = tree.query(cells, k=1, distance_upper_bound=float(W.max()) + 3.0)
    hit = np.isfinite(d)
    out = h.ravel().copy()
    ii = idx[hit]
    w = 1.0 - _smooth(W[ii], W[ii] + 3.0, d[hit])
    t_cell = np.where(d[hit] <= W[ii], T[ii], np.clip(T[ii], out[hit] - 2.5, out[hit] + 2.0))
    out[hit] = out[hit] * (1.0 - w) + t_cell * w
    return out.reshape(h.shape)


# ---------------------------------------------------------------------------
# The dressing the renderer stands: rocks, tree stands, silhouettes, cover
# ---------------------------------------------------------------------------
def _distance_to_lines(lines, U, V, cap):
    from scipy.spatial import cKDTree
    pts = [p for ln in lines for p in _densify(ln["pts"], 1.5)]
    if not pts:
        return np.full(U.shape, np.inf)
    tree = cKDTree(np.asarray(pts))
    d, _i = tree.query(np.stack([U.ravel(), V.ravel()], axis=1), k=1, distance_upper_bound=cap)
    return d.reshape(U.shape)


def _rocks(f, h, U, V, notes, line_d, fp_local):
    import shapely
    key = f["key"]
    rng = _rng(f"{key}|rocks")
    gy, gx = np.gradient(h, CELL)
    slope = np.hypot(gx, gy)
    base = ROCKINESS.get(f["biome"], 0.05)
    out = []
    step = 10.0
    n = int(SIDE * CELL / step)
    cand = rng.random((n, n, 5))
    sl = notes.get("sea_level")
    for a in range(n):
        for b in range(n):
            u = -HALF_MAP + (b + cand[a, b, 0]) * step
            v = -HALF_MAP + (a + cand[a, b, 1]) * step
            i, j = int(v + HALF_MAP), int(u + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            p = base * (1.0 + 3.0 * min(1.0, max(0.0, slope[i, j] - 0.3)))
            if "E" in notes:
                e = notes["E"][i, j]
                if -20.0 < e < 0.0 and "face" in notes:
                    p += 0.25
                if "talus" in notes and notes["talus"][i, j]:
                    p += 0.6
                if "face" in notes and notes["face"][i, j]:
                    continue
            elif f["biome"] in HIGH:
                if "talus" in notes and notes["talus"][i, j]:
                    p += 0.55
                if "face" in notes and notes["face"][i, j]:
                    continue
            if sl is not None and h[i, j] < sl + 0.2:
                continue
            if notes.get("broken_scrub"):
                p = max(p, 0.14)
            if "river" in notes and notes["river"]["D"][i, j] < notes["river"]["hw"] + 1.0:
                continue
            if line_d[i, j] < 4.0:
                continue
            if cand[a, b, 2] >= p:
                continue
            r = 0.5 + 2.6 * cand[a, b, 3] ** 2
            is_talus = ("talus" in notes and bool(notes["talus"][i, j])) or (
                f["biome"] in ("Mountainside", "Highland Pass") and slope[i, j] > 0.35
            )
            rk_kind = "talus" if is_talus else "outcrop"
            out.append({"x": u, "z": v, "r": round(r, 2), "h": round(r * (0.5 + 0.6 * cand[a, b, 4]), 2),
                        "kind": rk_kind})
    if f["hilltop"] and f["biome"] in ("Hills", "Foothills"):
        # a tor or two on the crown
        hh = np.where(np.hypot(U, V) < 220.0, h, -1e9)
        for t in range(2):
            i, j = np.unravel_index(int(np.argmax(hh)), hh.shape)
            cu, cv = j - HALF_MAP, i - HALF_MAP
            if math.hypot(cu, cv) > 25.0 and line_d[i, j] > 6.0:
                for k in range(4 + int(_unit(f"{key}|tor|{t}") * 4)):
                    a_ = _unit(f"{key}|tor|{t}|{k}|a") * 2 * math.pi
                    rr = 1.0 + 5.0 * _unit(f"{key}|tor|{t}|{k}|r")
                    r = 1.2 + 1.8 * _unit(f"{key}|tor|{t}|{k}|s")
                    out.append({"x": cu + rr * math.cos(a_), "z": cv + rr * math.sin(a_), "r": round(r, 2),
                                "h": round(r * 1.1, 2), "kind": "tor"})
            hh[max(0, i - 60):i + 60, max(0, j - 60):j + 60] = -1e9
    if notes.get("pass_cairn") is not None:
        cu, cv = notes["pass_cairn"]
        for k in range(5 + (_seed(f"{key}|cairn|n") % 3)):
            a_ = _unit(f"{key}|cairn|{k}|a") * 2.0 * math.pi
            rr = 0.6 + 2.8 * _unit(f"{key}|cairn|{k}|r")
            r = 0.9 + 1.4 * _unit(f"{key}|cairn|{k}|s")
            out.append({"x": cu + rr * math.cos(a_), "z": cv + rr * math.sin(a_), "r": round(r, 2),
                        "h": round(r * 1.2, 2), "kind": "tor"})
    if fp_local is not None and out:
        d = shapely.distance(fp_local, shapely.points([r["x"] for r in out], [r["z"] for r in out]))
        out = [r for r, dd in zip(out, d) if dd > 8.0 + r["r"]]
    out.sort(key=lambda r: -r["r"])
    out = out[:ROCK_CAP]

    site = f.get("site")
    site_clear = float(site["clear_r"]) if site is not None else 0.0
    extra = []
    # Sea stacks: on Cliffs, and on Coastline points whose form is "headland": 1-3 stacks 25-90 m seaward of the
    # cliff foot / waterline, r 4-10 m, h 10-28 m above sea level, >= 30 m apart, standing in water (below sea level).
    if ((f["biome"] == "Cliffs" and f.get("coast") and f["coast"]["kind"] == "cliff")
            or (f["biome"] == "Coastline" and f.get("form") == "headland")) \
            and sl is not None and notes.get("wl") is not None and len(notes["wl"]) > 0 and f.get("coast"):
        # the waterline as points (notes["wl"] is the offset along the coast normal at each tl, as the sea's
        # polygon is built), and the seaward direction is that normal
        wx, wz = notes["coast_dir"]
        wl = [(float(a * wx - t * wz), float(a * wz + t * wx)) for a, t in zip(notes["wl"], notes["tl"])]
        want_stacks = 1 + (_seed(f"{key}|stack|n") % 3)
        stacks = []
        for attempt in range(want_stacks * 16):
            if len(stacks) >= want_stacks:
                break
            frac = 0.2 + 0.6 * _unit(f"{key}|stack|{attempt}|t")
            idx = max(0, min(len(wl) - 1, int(frac * len(wl))))
            wx_pt, wz_pt = wl[idx]
            sd = 25.0 + 65.0 * _unit(f"{key}|stack|{attempt}|d")
            su = wx_pt + wx * sd
            sv = wz_pt + wz * sd
            if abs(su) > HALF_MAP - 14.0 or abs(sv) > HALF_MAP - 14.0:
                for sd_try in (55.0, 40.0, 28.0):
                    su_try = wx_pt + wx * sd_try
                    sv_try = wz_pt + wz * sd_try
                    if abs(su_try) <= HALF_MAP - 14.0 and abs(sv_try) <= HALF_MAP - 14.0:
                        su, sv = su_try, sv_try
                        break
            if abs(su) > HALF_MAP - 12.0 or abs(sv) > HALF_MAP - 12.0:
                continue
            i, j = int(sv + HALF_MAP), int(su + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            sr = round(4.0 + 6.0 * _unit(f"{key}|stack|{attempt}|r"), 2)
            sh = round(10.0 + 18.0 * _unit(f"{key}|stack|{attempt}|h"), 2)
            if h[i, j] >= sl - 0.05 or float(_sample(h, [su], [sv])[0]) >= sl - 0.05:
                continue
            if site is not None and math.hypot(su, sv) - sr <= site_clear:
                continue
            if line_d[i, j] < 4.0 + sr:
                continue
            if fp_local is not None and float(shapely.distance(fp_local, shapely.points(su, sv))) <= 8.0 + sr:
                continue
            if any(math.hypot(su - prev["x"], sv - prev["z"]) < 30.0 for prev in stacks):
                continue
            stacks.append({"x": round(su, 2), "z": round(sv, 2), "r": sr, "h": sh, "kind": "stack"})
        extra.extend(stacks)

    # Shelf rocks: low bedded rock platforms along a rocky waterline (Coastline "headland" and "shingle_spit",
    # r 5-14, h 0.5-1.5) and on Riverbank "braided" as gravel bars (r 4-9, h 0.3-0.8) in the river bed between channels.
    if f["biome"] == "Coastline" and f.get("form") in ("headland", "shingle_spit") and notes.get("wl") is not None and len(notes["wl"]) > 0 and f.get("coast"):
        # the waterline as points (notes["wl"] is the offset along the coast normal at each tl, as the sea's
        # polygon is built), and the seaward direction is that normal
        wx, wz = notes["coast_dir"]
        wl = [(float(a * wx - t * wz), float(a * wz + t * wx)) for a, t in zip(notes["wl"], notes["tl"])]
        n_shelves = 3 + (_seed(f"{key}|shelf|n") % 4)
        shelves = []
        for s_idx in range(n_shelves * 4):
            if len(shelves) >= n_shelves:
                break
            frac = 0.18 + 0.64 * _unit(f"{key}|shelf|{s_idx}|t")
            idx = max(0, min(len(wl) - 1, int(frac * len(wl))))
            wx_pt, wz_pt = wl[idx]
            off = -2.0 + 5.0 * _unit(f"{key}|shelf|{s_idx}|o")
            su = wx_pt + wx * off
            sv = wz_pt + wz * off
            if abs(su) > HALF_MAP - 16.0 or abs(sv) > HALF_MAP - 16.0:
                continue
            i, j = int(sv + HALF_MAP), int(su + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            sr = round(5.0 + 9.0 * _unit(f"{key}|shelf|{s_idx}|r"), 2)
            sh = round(0.5 + 1.0 * _unit(f"{key}|shelf|{s_idx}|h"), 2)
            if site is not None and math.hypot(su, sv) - sr <= site_clear:
                continue
            if line_d[i, j] < 4.0 + sr:
                continue
            if fp_local is not None and float(shapely.distance(fp_local, shapely.points(su, sv))) <= 8.0 + sr:
                continue
            shelves.append({"x": round(su, 2), "z": round(sv, 2), "r": sr, "h": sh, "kind": "shelf"})
        extra.extend(shelves)
    elif f["biome"] == "Riverbank" and f.get("form") == "braided" and notes.get("braid_bars"):
        for b_idx, (bx, bz) in enumerate(notes["braid_bars"]):
            if abs(bx) > HALF_MAP - 16.0 or abs(bz) > HALF_MAP - 16.0:
                continue
            i, j = int(bz + HALF_MAP), int(bx + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            sr = round(4.0 + 5.0 * _unit(f"{key}|braid_shelf|{b_idx}|r"), 2)
            sh = round(0.3 + 0.5 * _unit(f"{key}|braid_shelf|{b_idx}|h"), 2)
            if site is not None and math.hypot(bx, bz) - sr <= site_clear:
                continue
            if line_d[i, j] < 4.0 + sr:
                continue
            if fp_local is not None and float(shapely.distance(fp_local, shapely.points(bx, bz))) <= 8.0 + sr:
                continue
            extra.append({"x": round(bx, 2), "z": round(bz, 2), "r": sr, "h": sh, "kind": "shelf"})

    # Spoil heap on Mine Shaft: 1-3 low cones of waste rock (kind "spoil", r 6-14 m, h 2-5 m) downhill of the shaft.
    if f.get("kind") == "Mine Shaft" and f.get("landmark") is not None:
        lm_m = f["landmark"]
        cx_m, cz_m = f["center"]
        hf_b = next((b for b in lm_m["massing"] if b.get("shape") == "headframe"), lm_m["massing"][0])
        hu, hv = float(hf_b["x"]) - cx_m, float(hf_b["z"]) - cz_m
        y_shaft = float(_sample(h, [hu], [hv])[0])
        dh_x, dh_z = _dir(float(f["tilt"][1]))
        px_d, pz_d = -dh_z, dh_x
        n_spoil = 1 + (_seed(f"{key}|spoil|n") % 3)
        spoils = []
        for s_i in range(n_spoil):
            sr = round(6.5 + 7.0 * _unit(f"{key}|spoil|{s_i}|r"), 2)
            sh = round(2.2 + 2.5 * _unit(f"{key}|spoil|{s_i}|h"), 2)
            base_lat = (s_i - 0.5 * (n_spoil - 1)) * 12.0 + (-2.5 + 5.0 * _unit(f"{key}|spoil|{s_i}|lat"))
            base_d = 22.0 + 10.0 * _unit(f"{key}|spoil|{s_i}|d")
            chosen = None
            for d_try in (base_d, base_d + 8.0, base_d + 16.0, base_d + 24.0, 20.0, 32.0, 44.0):
                for l_off in (0.0, 8.0, -8.0, 16.0, -16.0, 24.0, -24.0):
                    su = hu + dh_x * d_try + px_d * (base_lat + l_off)
                    sv = hv + dh_z * d_try + pz_d * (base_lat + l_off)
                    if abs(su) > HALF_MAP - 20.0 or abs(sv) > HALF_MAP - 20.0:
                        continue
                    ii_s, jj_s = int(sv + HALF_MAP), int(su + HALF_MAP)
                    if not (0 <= ii_s < SIDE and 0 <= jj_s < SIDE):
                        continue
                    if line_d[ii_s, jj_s] < sr + 3.0:
                        continue
                    if fp_local is not None and float(shapely.distance(fp_local, shapely.points(su, sv))) <= sr + 2.5:
                        continue
                    if any(math.hypot(su - p["x"], sv - p["z"]) < max(7.0, (sr + p["r"]) * 0.55) for p in spoils):
                        continue
                    y_cand = float(_sample(h, [su], [sv])[0])
                    score = (0 if y_cand <= y_shaft else 1, y_cand, abs(l_off))
                    if chosen is None or score < chosen[0]:
                        chosen = (score, su, sv)
            if chosen is None:
                su = hu + dh_x * (24.0 + 10.0 * s_i) + px_d * base_lat
                sv = hv + dh_z * (24.0 + 10.0 * s_i) + pz_d * base_lat
            else:
                _, su, sv = chosen
            spoils.append({"x": round(su, 2), "z": round(sv, 2), "r": sr, "h": sh, "kind": "spoil"})
        extra.extend(spoils)

    if extra:
        out = out[:max(0, ROCK_CAP - len(extra))] + extra
    return out


def _pick(table, u):
    tot = sum(w for _n, w in table)
    acc = 0.0
    for name, w in table:
        acc += w / tot
        if u < acc:
            return name
    return table[-1][0]


def _stands(f, h, U, V, notes, line_d, road_w_at):
    key = f["key"]
    rng = _rng(f"{key}|stands")
    field = 0.5 + 0.5 * _noise2(f"{key}|woodfield", 150.0)
    gy, gx = np.gradient(h, CELL)
    slope = np.hypot(gx, gy)
    table = SPECIES[f["biome"]]
    is_carr = f["biome"] == "Wetlands" and f.get("form") == "carr"
    is_old_wood = bool(notes.get("old_wood"))
    glade_r = notes.get("glade_r")
    clearing_r = notes.get("clearing_r")
    dene_D = notes.get("dene_D")
    dene_hw = float(notes.get("dene_hw", 18.0))
    if is_carr:
        table = (("birch", 0.48), ("dead", 0.42), ("bush", 0.10))
    elif is_old_wood:
        table = (("oak", 0.56), ("lime", 0.24), ("birch", 0.12), ("dead", 0.08))
    if not is_carr and f["kind"] in DEAD_KINDS:
        table = table + (("dead", 0.35),)
    built = f["landmark"] is not None
    site = f.get("site")
    sl = notes.get("sea_level")
    step = 34.0
    n = int(SIDE * CELL / step) + 1
    cand = rng.random((n, n, 6))
    out = []
    min_dc = max(
        float(site["clear_r"]) if site is not None else 0.0,
        float(glade_r) if glade_r is not None else 0.0,
        float(clearing_r) if clearing_r is not None else 0.0,
    )
    for a in range(n):
        for b in range(n):
            u = -HALF_MAP + (b + cand[a, b, 0]) * step
            v = -HALF_MAP + (a + cand[a, b, 1]) * step
            i, j = int(v + HALF_MAP), int(u + HALF_MAP)
            if not (0 <= i < SIDE and 0 <= j < SIDE):
                continue
            dc = math.hypot(u, v)
            brg = _bearing(u, v)
            k = brg / 45.0
            k0 = int(math.floor(k)) % 8
            fr = k - math.floor(k)
            dens = f["woods"][k0] * (1.0 - fr) + f["woods"][(k0 + 1) % 8] * fr
            if dene_D is not None and dene_D[i, j] < dene_hw + 12.0:
                dens = max(dens, 0.72)
            if glade_r is not None and float(glade_r) < dc <= float(glade_r) + 110.0:
                dens = min(1.0, max(dens, 0.68) + 0.18)
            if field[i, j] >= dens * (1.45 if is_carr else (1.50 if glade_r is not None else 1.15)):
                continue
            if slope[i, j] > 0.8:
                continue
            if sl is not None and h[i, j] < sl + 1.0:
                continue
            if "E" in notes:
                e = notes["E"][i, j]
                lim = -(notes.get("beach_w", 0.0) + 8.0) if "beach" in notes else -8.0
                if e > lim:
                    continue
            if "river" in notes and notes["river"]["D"][i, j] < notes["river"]["hw"] + 6.0:
                continue
            if any(math.hypot(u - p["c"][0], v - p["c"][1]) < p["r"] + 4.0 for p in notes.get("pools", [])):
                continue
            if any(lg["mask"][i, j] for lg in notes.get("lagoons", []) if "mask" in lg):
                continue
            if any(cr["D"][i, j] < cr["width"] * 0.5 + 3.0 for cr in notes.get("creeks", []) if "D" in cr):
                continue
            if any(bc["D"][i, j] < bc["width"] * 0.5 + 3.0 for bc in notes.get("braid_channels", []) if "D" in bc):
                continue
            if "site_rock_mask" in notes and notes["site_rock_mask"][i, j]:
                continue
            r = (18.0 + 26.0 * cand[a, b, 2]) if is_old_wood else (10.0 + 20.0 * cand[a, b, 2])
            keep_r = float(site["pad_r"]) if site else (16.0 if built else 10.0)
            if glade_r is not None:
                keep_r = max(keep_r, float(glade_r) - 4.0)
            if clearing_r is not None:
                keep_r = max(keep_r, float(clearing_r) - 4.0)
            clear = r + keep_r
            if dc < clear:
                r = dc - keep_r
            rd = line_d[i, j]
            if np.isfinite(rd):
                r = min(r, rd - road_w_at(u, v) / 2.0 - 2.0)
            if r < 6.0 or (min_dc > 0.0 and dc <= min_dc + 0.02):
                continue
            species = _pick(table, cand[a, b, 3])
            if f["biome"] not in HIGH and h[i, j] > 30.0 and species not in ("bush", "dead"):
                species = _pick(HIGH_SPECIES, cand[a, b, 3])
            stand_dens = 0.4 + 0.5 * min(1.0, dens) * (0.5 + 0.5 * cand[a, b, 4])
            if is_carr:
                stand_dens = min(0.95, stand_dens + 0.18)
            elif glade_r is not None and dc <= float(glade_r) + 110.0:
                stand_dens = min(0.95, stand_dens + 0.22)
            out.append({"species": species, "x": u, "z": v, "r": round(r, 1),
                        "density": round(stand_dens, 2)})
    if glade_r is not None:
        gr = max(float(glade_r), min_dc)
        for k_g in range(10):
            ang_g = (2.0 * math.pi * k_g / 10.0) + (_unit(f"{key}|glade_ring|{k_g}|a") - 0.5) * 0.25
            dc_g = gr + 9.0 + 12.0 * _unit(f"{key}|glade_ring|{k_g}|d")
            ug, vg = dc_g * math.cos(ang_g), dc_g * math.sin(ang_g)
            ig, jg = int(vg + HALF_MAP), int(ug + HALF_MAP)
            if not (0 <= ig < SIDE and 0 <= jg < SIDE) or slope[ig, jg] > 0.8:
                continue
            if sl is not None and h[ig, jg] < sl + 1.0:
                continue
            if "river" in notes and notes["river"]["D"][ig, jg] < notes["river"]["hw"] + 6.0:
                continue
            rg = 11.0 + 10.0 * _unit(f"{key}|glade_ring|{k_g}|r")
            keep_rg = max(float(site["pad_r"]) if site else (16.0 if built else 10.0), gr - 4.0)
            if dc_g < rg + keep_rg:
                rg = dc_g - keep_rg
            rd_g = line_d[ig, jg]
            if np.isfinite(rd_g):
                rg = min(rg, rd_g - road_w_at(ug, vg) / 2.0 - 2.0)
            if rg < 6.0 or dc_g <= min_dc + 0.05:
                continue
            sp_g = _pick(table, _unit(f"{key}|glade_ring|{k_g}|s"))
            out.append({"species": sp_g, "x": ug, "z": vg, "r": round(rg, 1),
                        "density": round(0.76 + 0.16 * _unit(f"{key}|glade_ring|{k_g}|dn"), 2)})
    out = out[:160]
    for k, b in enumerate(notes.get("braid_islands", [])):
        # low scrub on the larger bars, a few bushes along the long axis; the smaller ones stay bare gravel
        if b["wd"] < 4.4 or _unit(f"{key}|isl|{k}|scrub") < 0.3:
            continue
        cx, cz = b["c"]
        out.append({"species": "bush", "x": round(cx, 2), "z": round(cz, 2), "r": round(b["wd"] * 0.7, 1),
                    "density": round(0.35 + 0.25 * _unit(f"{key}|isl|{k}|dn"), 2)})
    return out


def _silhouettes(conn, f):
    from db import open_country as oc
    county = oc._county_of(conn, f["point"])
    if county is None:
        return []
    wx, wy = f["world"]
    rows = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode) WHERE m.type IN $t "
                       "RETURN m.id, m.type, m.x, m.y ORDER BY m.id",
                 {"c": county["id"], "t": list(SILHOUETTE_TYPES)})
    out = []
    for mid, mtype, mx, my in rows:
        if mx is None or my is None:
            continue
        d = math.hypot(mx - wx, my - wy)
        if d < 1.0 or d > SILHOUETTE_REACH:
            continue
        out.append({"kind": SILHOUETTE_TYPES[mtype], "bearing_deg": round(_bearing(mx - wx, my - wy), 1),
                    "dist_m": round(d * M_PER_UNIT, 1), "id": mid})
    out.sort(key=lambda s: s["dist_m"])
    keep, seen_castle = [], False
    for s in out:
        if s["kind"] == "castle" and not seen_castle:
            seen_castle = True
            keep.append(s)
        elif len(keep) < 7:
            keep.append(s)
    if f["mountains"] and not any(s["kind"] == "mountains" for s in keep):
        keep.append({"kind": "mountains", "bearing_deg": round(f["mountains"]["bearing"], 1),
                     "dist_m": round(max(1500.0, f["mountains"]["dist"]), 1), "id": None})
    return keep


# ---------------------------------------------------------------------------
# BUILD & THE LAYOUT CONTRACT (S1b water landmarks contract addition)
#
# Coordinate frame & yaw convention (all massing blocks and layout fields):
#   - Coordinates (x, z) and [x, z] are in the host's local frame (metres; x east, z south; map north is -z).
#   - `yaw` is in DEGREES, clockwise from map north (-z), matching `landmark.yaw` and the interior room rotation:
#       local = (px * cos(yaw) - py * sin(yaw), px * sin(yaw) + py * cos(yaw)).
#     A block's width `w` runs along EX = (cos(yaw), sin(yaw)); its length/depth `d` runs along
#     EZ = (-sin(yaw), cos(yaw)); the front / waterward direction (`landmark.door_dir`) is
#     -EZ = (sin(yaw), -cos(yaw)).
#
# New `landmark.massing` shapes and fields (S1b):
#   1. shape: 'jetty' (Ferry Crossing, shore/river Fishing Shack, Swamp Witch's Hut plank walkway)
#      - x: float (m)         block centre x in the local frame
#      - z: float (m)         block centre z in the local frame
#      - w: float (m)         deck width across EX (2.0-3.0 m)
#      - d: float (m)         deck length along EZ (8.0-14.0 m); foot on land at (x, z) - (d/2)*door_dir,
#                             outer end in water at (x, z) + (d/2)*door_dir
#      - yaw: float (deg)     orientation in degrees (-EZ = door_dir points from foot on land out into water)
#      - deck_y: float (m)    deck height above the water level (0.5-0.9 m for river/shore jetty;
#                             0.3-0.6 m for Swamp Witch's Hut plank walkway)
#      - pile_step: float (m) spacing between timber pile pairs along `d` (1.8-2.5 m)
#      - (also carries h = deck_y, roof = 'none' for base WildMass compatibility)
#
#   2. shape: 'slip' (beach-form Fishing Shack timber slipway)
#      - Same fields and frame as 'jetty' (`x`, `z`, `w` 2.0-3.0 m, `d` 8.0-14.0 m, `yaw` deg, `pile_step` m),
#        with `deck_y`: 0.0 (m, running down the beach surface into the water; `h`: 0.2, `roof`: 'none').
#
#   3. shape: 'raft' (Ferry Crossing cable ferry raft moored at the jetty's outer end)
#      - x: float (m)         raft centre x in the local frame
#      - z: float (m)         raft centre z in the local frame
#      - w: float (m)         raft width across EX (3.0-4.0 m)
#      - d: float (m)         raft length along EZ (5.0-7.0 m)
#      - yaw: float (deg)     orientation in degrees (aligned with the jetty)
#      - deck_y: float (m)    0.2 (m, height of raft deck above the river water level; `h`: 0.2, `roof`: 'none')
#
#   4. shape: 'box' optional field `stilts_h` (Swamp Witch's Hut)
#      - stilts_h: float (m)  optional (1.2-2.0 m): how far the ground under and round the hut is SUNK below its
#                             floor (_pad's wet hollow). The floor, the walls and the rooms stay at the pad
#                             (y = 0, the tier's storey 0); the timber stilts run from the sunk ground up to it.
#
#   5. shape: 'cave_mouth' (Smuggler's Cove exterior opening in the cliff rock face at the cliff foot)
#      - x: float (m)         opening centre x in the local frame (at the front door on the rock face)
#      - z: float (m)         opening centre z in the local frame
#      - yaw: float (deg)     orientation in degrees (-EZ = door_dir faces outward to the sea;
#                             +EZ = -door_dir goes back into the cliff rock face)
#      - w: float (m)         opening width across EX (4.0-7.0 m)
#      - h: float (m)         opening arch height above the floor y = 0 (3.0-5.0 m)
#      - depth: float (m)     how far the dark cave recess goes into the cliff (6.0-10.0 m; also in `d`, `roof`: 'none')
#
# New top-level `wild_layout` fields (S1b):
#   - ferry_rope: [[x1, z1], [x2, z2]] | None (metres, local frame)
#       On Ferry Crossing, the two endpoints of the ferry rope spanning from the near river bank [x1, z1]
#       to the far river bank [x2, z2] on a straight line through the moored raft's centre (raft.x, raft.z).
#       None (or omitted on old layouts) for other kinds.
#   - paths entry `{"w": PATH_W, "pts": [...], "to": "cove"}` on Smuggler's Cove:
#       Worn switchback path zigzagging down from the cliff top (`track` end) to the cove and cave mouth,
#       with each leg's terrain slope <= 1 in 3.
#
# ---------------------------------------------------------------------------
# BUILD & THE LAYOUT CONTRACT (S2 high-ground kinds contract addition)
#
# Coordinate frame & yaw convention (all massing blocks, rocks, and site sub-objects):
#   - Coordinates (x, z) and [x, z] are in the host's local frame (metres; x east, z south; map north is -z).
#   - `yaw` and `bearing` are in DEGREES, clockwise from map north (-z):
#       unit direction for `bearing`: (sin(bearing), -cos(bearing)).
#       For a block with `yaw`: EX = (cos(yaw), sin(yaw)) across `w`; EZ = (-sin(yaw), cos(yaw)) along `d`/`depth`;
#       outward / front direction is -EZ = (sin(yaw), -cos(yaw)); inward / into-hill direction is +EZ = (-sin(yaw), cos(yaw)).
#   - Ground datum: y = 0 is the landmark's pad or the median ground height inside `site.pad_r`.
#
# New `landmark.massing` shapes and fields (S2):
#   1. shape: 'headframe' (Mine Shaft timber/iron winding frame standing over the shaft beside the winding house box)
#      - x: float (m)         block centre x in the local frame (outside the winding house box)
#      - z: float (m)         block centre z in the local frame (outside the winding house box)
#      - yaw: float (deg)     orientation in degrees (matching `landmark.yaw`)
#      - w: float (m)         square footprint width across EX and EZ (3.5-5.0 m; `d` equals `w`, `roof`: 'none')
#      - h: float (m)         height from the pad (y = 0) up to the headframe sheave wheel (8.0-12.0 m)
#
#   2. shape: 'adit' (Mine Shaft horizontal tunnel portal cut into the hillside beside the winding house, when sloped)
#      - Same fields and meaning as 'cave_mouth':
#      - x: float (m)         portal opening centre x in the local frame (outside the winding house box; the `track` ends here)
#      - z: float (m)         portal opening centre z in the local frame
#      - yaw: float (deg)     orientation in degrees (-EZ = (sin(yaw), -cos(yaw)) faces outward toward the track;
#                             +EZ = (-sin(yaw), cos(yaw)) runs into the hillside)
#      - w: float (m)         portal opening width across EX (2.5-3.5 m)
#      - h: float (m)         portal opening height above the floor y = 0 (2.5-3.2 m)
#      - depth: float (m)     how far the dark adit recess runs into the hillside along +EZ (6.0-10.0 m; also in `d`, `roof`: 'none')
#
#   3. shape: 'box' optional fields `material_upper` and `roof_pitch` (Alpine Cabin)
#      - Note on `WildMass` in `game/src/world/wild/layout.ts`: `WildMass` previously had no ridge pitch field
#        (`roofSpec` in `landmark.ts` derived roof pitch solely from `roof`). The server emits `roof_pitch` (deg)
#        on the Alpine Cabin box so the renderer can pitch its slate roof steeply without guessing.
#      - material_upper: 'timber' | 'stone' | 'rubble' (optional)
#          On Alpine Cabin (`landmark.material == 'stone'`, two-storey `h = 5.6` m), `material_upper: 'timber'`
#          marks a stone ground storey with a timber upper storey under the steep roof.
#      - roof_pitch: float (deg, optional, 30.0-65.0; 50.0-56.0 deg on Alpine Cabin)
#          Ridge roof pitch angle in degrees from horizontal.
#      - Together with an uphill woodpile `lean_to` block (`shape: 'lean_to'`, `low_dir` pointing away from the
#        uphill cabin wall) and outdoor `Woodpile` / `Log Stack` props.
#
# New `rocks` kind (S2):
#   - kind: 'spoil' (Mine Shaft spoil heap: 1-3 low cones of waste rock downhill of the shaft)
#      - x: float (m)         cone centre x in the local frame (downhill of the headframe, outside the footprint and roads)
#      - z: float (m)         cone centre z in the local frame
#      - r: float (m)         cone base radius (6.0-14.0 m)
#      - h: float (m)         cone height above the terrain (2.0-5.0 m)
#
# New `wild_layout.site` sub-objects for scene-mode high-ground kinds (S2):
#   1. `site.face` on Quarry (`{"bearing", "w", "tiers", "tier_h", "tier_d"}`):
#      - Stepped quarry face cut into the ground on the uphill / road-free side of the site, starting outside
#        `site.pad_r` and never overlapping the site pad or any road:
#      - bearing: float (deg) compass bearing (0-360, clockwise from map north -z) from `center` [cx, cz] toward the quarry face
#      - w: float (m)         width of the quarry face across the perpendicular axis (25.0-45.0 m)
#      - tiers: int           number of stepped benches (2-4)
#      - tier_h: float (m)    height of each bench riser (3.0-5.0 m)
#      - tier_d: float (m)    depth of each flat bench step along `bearing` (4.0-8.0 m)
#
#   2. `site.cave` on Cave Entrance (`{"x", "z", "yaw", "w", "h", "depth"}`):
#      - Cave mouth in a sculpted rock outcrop/face (8.0-15.0 m high above the site pad) behind the site (away from
#        the road, outside `site.pad_r`), with the same fields and meaning as `cave_mouth` (reuses the Smuggler's Cove cave):
#      - x: float (m)         opening centre x in the local frame (at the foot of the sculpted rock face)
#      - z: float (m)         opening centre z in the local frame
#      - yaw: float (deg)     orientation in degrees (-EZ = (sin(yaw), -cos(yaw)) faces the site centre;
#                             +EZ = (-sin(yaw), cos(yaw)) goes into the sculpted rock face)
#      - w: float (m)         opening width across EX (4.0-7.0 m)
#      - h: float (m)         opening arch height above y = 0 (3.0-5.0 m)
#      - depth: float (m)     depth of the cave recess into the rock face along +EZ (6.0-10.0 m)
#
#   3. `site.peak` on Griffon's Peak (`{"x", "z", "h", "eyrie_r"}`):
#      - Rocky crag knoll summit rising beside the site (outside `site.pad_r` and clear of all roads), steep on
#        three sides and with a walkable scramble up the side facing the site (terrain slope <= 1 in 1.5 along the scramble):
#      - x: float (m)         summit/eyrie centre x in the local frame
#      - z: float (m)         summit/eyrie centre z in the local frame
#      - h: float (m)         summit height above the site pad y = 0 (10.0-18.0 m; sculpted into the heightmap)
#      - eyrie_r: float (m)   radius of the flat eyrie crown at the summit (2.0-3.5 m)
# ---------------------------------------------------------------------------
# BUILD & THE LAYOUT CONTRACT (S3b lowland built landmarks & branch kinds contract addition)
#
# All coordinates are in the host's local frame in metres (`x` east, `z` south, `y` up; the landmark's floor pad
# is at `y = 0`). Orientation `yaw` is in degrees (0-360, clockwise from map north `-z`): for any block with
# `yaw = theta`, local right is `EX = (cos(theta), sin(theta))` and local depth is `EZ = (-sin(theta), cos(theta))`,
# with `-EZ = (sin(theta), -cos(theta))` pointing out the front / door / windward side.
#
# New `landmark.massing[]` shapes and fields:
#
#   1. `shape == "clamp"` (Charcoal Burner's Kiln — two blocks beside the burner's hut):
#      - Turf-covered dome of stacked wood (active smoking clamp) and a spent clamp ring beside it:
#      - x: float (m)         clamp centre x in the local frame
#      - z: float (m)         clamp centre z in the local frame
#      - yaw: float (deg)     block orientation in degrees
#      - r: float (m)         circular base radius (2.5-4.0 m)
#      - h: float (m)         dome height above y = 0: 1.6-2.4 m for the active smoking clamp; 0.3 m for the spent clamp ring
#
#   2. `shape == "palisade"` (Ranger's Outpost, Bandit Hideout, Isolated Monastery, Farmstead):
#      - Closed perimeter wall / stake-ring / fence polyline around the yard or hollow rim with a single entrance gap:
#      - x: float (m)         bounding-ring centre x in the local frame
#      - z: float (m)         bounding-ring centre z in the local frame
#      - w: float (m)         width across EX in metres
#      - d: float (m)         depth along EZ in metres
#      - h: float (m)         wall/stake height in metres (2.2-3.0 m on Ranger's Outpost and Bandit Hideout;
#                             1.2 m on Isolated Monastery cloister court; 1.2-1.5 m on Farmstead yard wall/fence)
#      - yaw: float (deg)     block orientation in degrees
#      - roof: "none"         open enclosure
#      - material: str        `"timber"` (stakes/palisade/fence) or `"stone"` (monastery cloister court wall / stone yard wall)
#      - ring: [[x, z], ...]  closed polyline of >= 4 vertices in the local frame (`ring[0] == ring[-1]`) tracing the perimeter
#      - gate: [x, z]         gap centre in the local frame on the perimeter segment where the entrance track enters
#
#   3. `shape == "tower"` reuse additions (Ranger's Outpost watch platform, Windmill tower, Isolated Monastery bell tower):
#      - parapet: float (m)   (optional, 0.8-1.4 m) timber/stone parapet rail height around the flat top when `roof == "none"`
#                             (used on Ranger's Outpost corner watch platform, `r_base == r_top`)
#      - material: str        (optional, `"timber"` | `"stone"` | `"rubble"`) per-block material override
#      - On Windmill: tapering `"stone"` or `"timber"` tower (`r_top < r_base`, `h` 8.0-12.0 m) rising over the mill rooms.
#      - On Isolated Monastery: `"stone"` bell tower (`h` 8.0-12.0 m) at one end of the church box.
#
#   4. `shape == "sails"` (Windmill):
#      - Four-sail wind rotor mounted near the top of the windmill tower facing the prevailing wind (keyed hash bearing):
#      - x: float (m)         rotor hub x in the local frame (projected onto the windward face of the tower cap)
#      - z: float (m)         rotor hub z in the local frame
#      - yaw: float (deg)     rotor orientation in degrees (`-EZ = (sin(yaw), -cos(yaw))` points into the prevailing wind,
#                             the direction the sail sweep faces; the sail arms sweep in the plane perpendicular to `-EZ`)
#      - r: float (m)         sail radius from hub to tip (6.0-9.0 m)
#      - hub_h: float (m)     height of the rotor hub above y = 0 (6.5-11.5 m, near the top of the tower)
#
#   5. `shape == "wheel"` (Watermill):
#      - Vertical waterwheel mounted against the stream-side wall of the mill box beside the river or mill race:
#      - x: float (m)         wheel centre x in the local frame (just outside the stream-side wall of the mill box)
#      - z: float (m)         wheel centre z in the local frame
#      - yaw: float (deg)     wheel orientation in degrees (`EZ = (-sin(yaw), cos(yaw))` lies in the wheel's vertical
#                             plane of rotation along the mill wall and stream flow; `EX = (cos(yaw), sin(yaw))` is the
#                             axle axis perpendicular to the mill wall)
#      - r: float (m)         wheel radius (2.0-3.0 m)
#      - w: float (m)         wheel rim/bucket width along the axle `EX` (0.8-1.2 m)
#
# Terrain & water additions for S3b kinds:
#   - Bandit Hideout: set into a sculpted hollow 3.0-6.0 m deep (`y = 0` at the hideout floor datum; the surrounding
#     rim rises 3.0-6.0 m above `y = 0` where the `palisade` ring stands, and the entrance track drops down a graded
#     cut through the palisade `gate` to the door at `y = 0`).
#   - Watermill: when the place has no river in `layout["water"]`, a narrow `"river"` water entry (the mill race,
#     `width` 2.0-4.0 m) is sculpted and emitted in `layout["water"]` running past the stream-side `'wheel'`.
#   - Branch kinds (`Windmill`, `Watermill`, `Isolated Monastery`, `Farmstead`): when the Structure's interior `Room`
#     nodes exist, `layout["landmark"]` is built around their exact local footprints (one `box` per room group or
#     storey, heights from room levels, `door` and `entrance_room` taken from the existing `CONNECTS_TO` entrance
#     edge). When a branch Structure has no rooms yet (never generated), `layout["landmark"]` is `None`.
# ---------------------------------------------------------------------------
def _pick_setpiece_bearing(f, roads, paths, r_inner, r_outer, half_w):
    """Choose a compass bearing (deg) for a scene set-piece (Quarry face, Cave Entrance rock outcrop, Griffon's Peak
    crag knoll) aligned as closely as possible with the uphill direction while keeping the set-piece envelope
    `[r_inner, r_outer] x [-half_w, half_w]` clear of every road and path."""
    up_brg = (float(f["tilt"][1]) + 180.0) % 360.0
    way_pts = []
    for ln in roads + paths:
        hw = float(ln.get("w", PATH_W)) * 0.5 + 3.5
        for px, pz in _densify(ln.get("pts") or [], 2.0):
            way_pts.append((float(px), float(pz), hw))
    if not way_pts:
        return round(up_brg, 2)
    best_brg = up_brg
    best_clr = -1e9
    for step_deg in range(0, 181, 5):
        for sgn in ((1,) if step_deg in (0, 180) else (1, -1)):
            cand = (up_brg + sgn * step_deg) % 360.0
            fx, fz = _dir(cand)
            rx_u, rz_u = -fz, fx
            min_clr = 1e9
            for px, pz, hw in way_pts:
                sp = px * fx + pz * fz
                tp = px * rx_u + pz * rz_u
                ds = max(0.0, r_inner - sp, sp - r_outer)
                dt = max(0.0, abs(tp) - half_w)
                clr = math.hypot(ds, dt) - hw
                if clr < min_clr:
                    min_clr = clr
            if min_clr >= 6.0:
                return round(cand, 2)
            if min_clr > best_clr:
                best_clr = min_clr
                best_brg = cand
    return round(best_brg, 2)


def _wheel_water_gap(notes, px, pz):
    """Metres from (px, pz) to the nearest water's EDGE among the scene's river and creeks (0 in it; 1e9 when the
    scene has none). The lines are in the same centred frame as the grid."""
    srcs = []
    if "river" in notes:
        srcs.append((notes["river"]["line"], float(notes["river"]["hw"])))
    for cr in notes.get("creeks", []):
        srcs.append((cr["line"], float(cr.get("hw", float(cr["width"]) * 0.5))))
    best = 1e9
    for line, hw in srcs:
        pts = [(float(a), float(b)) for a, b in line]
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            ex, ez = bx - ax, bz - az
            ll = ex * ex + ez * ez
            t = 0.0 if ll < 1e-12 else max(0.0, min(1.0, ((px - ax) * ex + (pz - az) * ez) / ll))
            best = min(best, math.hypot(px - (ax + t * ex), pz - (az + t * ez)) - hw)
    return max(0.0, best) if best < 1e8 else best


LANE_BANK = 0.6          # the sunken lane's banks: rise per metre across (31 degrees; rock shows from ~36)
LANE_GRADE = 0.2         # the lane bed's climb per metre from the door (11 degrees)
LANE_APRON = 4.0         # the bed is level for this far from the door
LANE_HW = 1.6            # half the lane's level bed (the track is 1.4 wide)
LANE_REACH = 80.0        # the lane follows the track this far from the door
LANE_LIP = 2.2           # the lip and the toe are rounded over about this much


def _hideout_lane(f, roads, paths):
    """The Bandit Hideout's lane: {"pts": [(u, v)] dense (0.4 m), from the door out along the worn path then the track
    that starts at the gate, `LANE_REACH` m of it, "lines": the road dicts it uses}. A hideout with no path takes a
    straight line along its door's direction."""
    lm = f["landmark"]
    cx, cz = f["center"]
    door = (float(lm["door"][0]) - cx, float(lm["door"][1]) - cz)
    ddx, ddz = lm["door_dir"]
    pts = [door]
    lines = []
    # the worn path that starts at the door (any world: not "the first path")
    own = [p for p in paths if p.get("pts") and min(
        math.hypot(p["pts"][0][0] - door[0], p["pts"][0][1] - door[1]),
        math.hypot(p["pts"][-1][0] - door[0], p["pts"][-1][1] - door[1])) < 1.5]
    if own:
        p0 = own[0]["pts"]
        if math.hypot(p0[0][0] - door[0], p0[0][1] - door[1]) > math.hypot(p0[-1][0] - door[0], p0[-1][1] - door[1]):
            p0 = list(reversed(p0))
        pts = [tuple(p) for p in p0]
        if math.hypot(pts[0][0] - door[0], pts[0][1] - door[1]) > 1.0:
            pts = [door] + pts
        end = pts[-1]
        for r in roads:
            a, b = r["pts"][0], r["pts"][-1]
            if min(math.hypot(a[0] - end[0], a[1] - end[1]), math.hypot(b[0] - end[0], b[1] - end[1])) < 3.0:
                rp = [tuple(p) for p in (r["pts"] if math.hypot(a[0] - end[0], a[1] - end[1]) <= math.hypot(
                    b[0] - end[0], b[1] - end[1]) else list(reversed(r["pts"])))]
                pts = pts + rp[1:]
                lines.append(r)
                break
    else:
        pts = [door, (door[0] + ddx * LANE_REACH, door[1] + ddz * LANE_REACH)]
    dense = _densify(pts, 0.4)
    arr = np.asarray(dense, dtype=np.float64)
    seg = np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1]))
    s = np.concatenate([[0.0], np.cumsum(seg)])
    keep = s <= LANE_REACH
    return {"pts": arr[keep], "s": s[keep], "lines": lines}


def _carve_lane(h, lane_arr, U, V):
    """Cut the sunken lane into `h` along `lane_arr` (dense points from the door): the bed climbs from the door at
    LANE_GRADE (level for LANE_APRON first) until it meets the ground, then rides it; the banks rise LANE_BANK per
    metre from the bed's edge, and the lip and the toe are rounded. The cut is a min with the ground, so it dies away by
    itself where the rim fades."""
    from scipy.ndimage import gaussian_filter1d
    from scipy.spatial import cKDTree
    if len(lane_arr) < 3:
        return h
    seg = np.hypot(np.diff(lane_arr[:, 0]), np.diff(lane_arr[:, 1]))
    s = np.concatenate([[0.0], np.cumsum(seg)])
    step = float(np.mean(seg)) if len(seg) else 0.4
    ground = _sample(h, lane_arr[:, 0], lane_arr[:, 1]).astype(np.float64)
    ground = gaussian_filter1d(ground, sigma=4.0 / step, mode="nearest")
    ramp = LANE_GRADE * np.maximum(0.0, s - LANE_APRON)
    bed = np.minimum(ground, ramp)
    bed = gaussian_filter1d(bed, sigma=2.5 / step, mode="nearest")
    bed = np.where(s <= LANE_APRON * 0.5, 0.0, bed)
    # never above the ground it rides (no causeway), never steeper than the grade: forward + backward
    # min passes lower the bed ahead of a steep drop instead of lifting it above the ground behind it
    bed = np.minimum(bed, ground)
    dmax = LANE_GRADE * step
    for i in range(1, len(bed)):
        bed[i] = min(bed[i], bed[i - 1] + dmax)
    for i in range(len(bed) - 2, -1, -1):
        if s[i] > LANE_APRON * 0.5:
            bed[i] = min(bed[i], bed[i + 1] + dmax)
    for i in range(1, len(bed)):
        bed[i] = max(bed[i], bed[i - 1] - dmax)
    reach = LANE_HW + 14.0
    tree = cKDTree(lane_arr)
    cells = np.stack([U.ravel(), V.ravel()], axis=1)
    d, idx = tree.query(cells, k=1, distance_upper_bound=reach)
    hit = np.isfinite(d)
    out = h.ravel().copy()
    di, ii = d[hit], idx[hit]
    x = np.maximum(di - LANE_HW, 0.0)
    e = 1.1
    # the bed height a cell reads is NOT the bed at its one nearest lane point: on the inside of a bend that point jumps
    # along the lane (the Voronoi seam), and the climbing bed jumped with it -- a 0.1 m dip across a bank. Average the
    # bed over the lane points about as near as the nearest one (a smooth weight in how much farther each is).
    kn = 24
    dk, ik = tree.query(cells[hit], k=kn, distance_upper_bound=reach)
    wk = np.exp(-(((dk - di[:, None]) / 1.0) ** 2))
    wk = np.where(np.isfinite(dk), wk, 0.0)
    bed_k = bed[np.minimum(ik, len(bed) - 1)]
    bed_c = (wk * bed_k).sum(axis=1) / np.maximum(wk.sum(axis=1), 1e-9)
    trench = bed_c + LANE_BANK * (np.sqrt(x * x + e * e) - e)
    g = out[hit]
    # a smooth minimum rounds the lip where the bank meets the ground
    k = LANE_LIP
    cut = np.minimum(g, trench) - np.maximum(k - np.abs(g - trench), 0.0) ** 2 / (4.0 * k)
    # (the smooth minimum sits below BOTH arguments where they are within k: never below the bed it is cut to)
    cut = np.maximum(cut, np.minimum(bed_c, g))
    out[hit] = cut
    # the bed itself: level across the track, eased into the banks
    w = 1.0 - _smooth(LANE_HW - 0.4, LANE_HW + 0.8, di)
    # where the bed rides the ground (no cut), the road's old dug shoulders are filled: the ground eases to the bed over
    # 4.5 m, so the road lies ON the rim's flank and not in a ditch of its own
    cut_depth = np.maximum(ground - bed, 0.0)[ii]
    w_fill = (1.0 - _smooth(LANE_HW, LANE_HW + 4.5, di)) * (1.0 - _smooth(0.15, 0.9, cut_depth))
    w = np.maximum(w, w_fill)
    out[hit] = out[hit] * (1.0 - w) + bed_c * w
    return out.reshape(h.shape)


def _sculpt_high_kinds(f, h, U, V, notes, roads, paths, line_d):
    """Sculpt the S2 high-ground set-pieces and S3b kind-specific landforms (Bandit Hideout hollow, Watermill
    mill race) into `h` after road grading/stamping so their heights are exact and their footprints never overlap
    the site pad or any road/path."""
    import shapely
    from shapely.geometry import Polygon
    kind = f.get("kind")
    key = f["key"]
    cx, cz = f["center"]
    R = np.hypot(U, V)

    if kind == "Bandit Hideout" and f.get("landmark") is not None:
        lm = f["landmark"]
        fp_poly = Polygon([(x - cx, z - cz) for x, z in lm["footprint"]])
        d_fp = shapely.distance(fp_poly, shapely.points(U.ravel(), V.ravel())).reshape(U.shape)
        hollow_d = round(_band((3.8, 5.4), _unit(f"{key}|hollow|d")), 2)
        y_rim = hollow_d * _smooth(1.0, 3.8, d_fp)
        w_hol = _smooth(1.0, 2.2, d_fp) * (1.0 - _smooth(24.0, 58.0, d_fp))
        h = h * (1.0 - w_hol) + np.maximum(h, y_rim) * w_hol
        # THE ENTRANCE IS A SUNKEN LANE (user, 2026-11-01: "the entrance road is a bit broken still"). It was a straight
        # slot with a smoothstep wall 3 m wide (~66 degrees, raw rock on every cell), a seam where the rim's weight
        # jumped at 18 m (a hard step across the track) and a road bed dug into the rim's outer flank (a pit with a dam
        # at its head). Now: every OTHER road simply rides the rim (the stamp again, on the raised ground), and the lane
        # from the door -- the worn path, then the track beyond the gate -- is a graded cut: a level flat bed, side banks
        # of LANE_BANK (31 degrees) rounded at the lip and the toe, the bed climbing from the door at LANE_GRADE and
        # riding the rim's flank beyond its crest. Where the rim fades the cut fades with it (it is a min with the rim).
        lane = _hideout_lane(f, roads, paths)
        lane_ids = {id(r) for r in lane["lines"]}
        rest = [r for r in roads if id(r) not in lane_ids]
        if rest:
            h = _stamp(h, rest)
        h = _carve_lane(h, lane["pts"], U, V)
        h = np.where(d_fp <= 0.8, 0.0, h)
        return h

    if kind == "Watermill" and f.get("landmark") is not None:
        lm = f["landmark"]
        w_blk = next((b for b in lm["massing"] if b.get("shape") == "wheel"), None)
        b_box = next((b for b in lm["massing"] if b.get("shape") == "box"), None)
        has_water = "river" in notes or bool(notes.get("creeks"))
        # THE WHEEL IN THE WATER (user, 2026-11-01: "Wheel isn't in the water"). The race below is dug only where
        # the scene has no river, and a Riverbank mill ALWAYS has one, a bank or more away from its wall; works.ts
        # then hangs the wheel dry on a launder (it dips its lowest bucket 0.42 m under the water only when the
        # water is within the wheel's own reach). So a STAMPED mill whose wheel stands out of reach of every river
        # and creek gets a short dug leat past it -- water and bed only a few metres either way, fading out -- and
        # the wheel stands in the leat. An unstamped (old) mill is left exactly as it was.
        leat = 0.0
        bank_mill = f.get("bank_mill")
        if bank_mill and w_blk is not None and "river" in notes:
            # THE WHEEL'S POOL (a riverside mill): the river already runs under the wheel (see _river), but the
            # channel is shallow at its edge, so the bed is scoured 0.95 m under the water in the wheel's own
            # footprint -- the lowest buckets (0.42 m under) turn clear of it. Only riverward of the wall and well
            # inside the 1.5 m beyond the edge where the client reads the bank (water.ts: the surface may not stand
            # higher than the lower bank there), so the surface stays level.
            rv_n = notes["river"]
            w_u, w_v = bank_mill["wheel"]
            p_w = (U - w_u) * rv_n["nx"] + (V - w_v) * rv_n["nz"]
            q_w = (U - w_u) * rv_n["flow"][0] + (V - w_v) * rv_n["flow"][1]
            half_w = bank_mill["w"] * 0.5
            chord = math.sqrt(max(0.0, bank_mill["r"] ** 2 - (bank_mill["r"] - 0.9) ** 2))
            wgt = (_smooth(-half_w, -half_w + 0.4, p_w) * (1.0 - _smooth(half_w + 0.2, half_w + 1.0, p_w))
                   * (1.0 - _smooth(chord, chord + 1.2, np.abs(q_w))))
            h = h * (1.0 - wgt) + np.minimum(h, float(rv_n["level"]) - 0.95) * wgt
            # THE SURFACE DOES NOT DIP (review 2026-11-01: "the river looks like it dips and goes back up again").
            # water.ts stands the ribbon at max(min(level, lower bank - 0.05), bed + 0.06), the banks read 1.5 m
            # past the channel's edge: wherever a bank there lies under the water, the surface falls to it. The
            # natural bank is never under level + 0.08, but a ford's road bed (_stamp smooths the profile along the
            # road, grading the banks down to the channel), the old leat's trench and the pad's skirt cut it. So
            # the strip from the edge to 2.6 m past it is held at least 0.1 m over the water, everywhere along the
            # reach (a road still crosses it: the bed stays under the water, a ford).
            hw_n = float(rv_n["hw"])
            w_lev = _smooth(hw_n, hw_n + 0.4, rv_n["D"]) * (1.0 - _smooth(hw_n + 2.2, hw_n + 3.2, rv_n["D"]))
            h = h * (1.0 - w_lev) + np.maximum(h, float(rv_n["level"]) + 0.1) * w_lev
        if w_blk is not None and b_box is not None and has_water and f.get("stamped_mill") and not bank_mill:
            gap = _wheel_water_gap(notes, float(w_blk["x"]) - cx, float(w_blk["z"]) - cz)
            if gap > float(w_blk.get("r") or 2.4) * 0.5 + 0.8:
                leat = round(15.0 + 4.0 * _unit(f"{key}|millrace|len"), 1)
        if w_blk is not None and b_box is not None and (not has_water or leat > 0.0):
            wu, wv = float(w_blk["x"]) - cx, float(w_blk["z"]) - cz
            bu, bv = float(b_box["x"]) - cx, float(b_box["z"]) - cz
            dx_w, dz_w = wu - bu, wv - bv
            ln_w = math.hypot(dx_w, dz_w) or 1.0
            nx_w, nz_w = dx_w / ln_w, dz_w / ln_w
            tx_w, tz_w = -nz_w, nx_w
            if leat > 0.0 and "river" in notes:
                # the leat runs the way the river does
                rfx, rfz = notes["river"]["flow"]
                if tx_w * rfx + tz_w * rfz < 0.0:
                    tx_w, tz_w = -tx_w, -tz_w
            mr_w = round(_band((2.2, 3.6), _unit(f"{key}|millrace|w")), 2)
            mr_hw = mr_w * 0.5
            # The race's water surface and bed. An old wheel block has no `level`: -0.25 and a bed 0.5 m under it, as
            # ever. A STAMPED mill's wheel block carries the level the plan hung its (low) hub for: hub - R + 0.42,
            # below the pad (y = 0, the gear floor's datum -- the same frame as the layout's y), so the lowest
            # buckets sit 0.42 m in the water; the bed is 0.5 m under it.
            race_lvl = float(w_blk["level"]) if w_blk.get("level") is not None else -0.25
            race_bed = race_lvl - 0.5
            S_mr = (U - wu) * nx_w + (V - wv) * nz_w
            T_mr = (U - wu) * tx_w + (V - wv) * tz_w
            meander_grid = mr_hw * 0.6 + (3.5 * _noise1(f"{key}|mr|m1", 90.0, T_mr)) * _smooth(18.0, 45.0, np.abs(T_mr))
            D_mr = np.abs(S_mr - meander_grid)
            if leat > 0.0:
                # a leat, not a river: the bed and the water end `leat` metres up and down the wall, the bed
                # shoaling to nothing over the last 5 m so the water's end is hidden by the bank
                D_mr = np.hypot(D_mr, np.maximum(0.0, np.abs(T_mr) - leat))
                along = 1.0 - _smooth(leat - 5.0, leat, np.abs(T_mr))
            else:
                along = 1.0
            fp_poly = Polygon([(x - cx, z - cz) for x, z in lm["footprint"]])
            d_fp = shapely.distance(fp_poly, shapely.points(U.ravel(), V.ravel())).reshape(U.shape)
            w_bed = ((1.0 - _smooth(mr_hw, mr_hw + 1.8, D_mr)) * _smooth(0.4, 1.2, d_fp)
                     * _smooth(3.2, 5.5, line_d) * along)
            h = h * (1.0 - w_bed) + np.minimum(h, race_bed) * w_bed
            tl = np.linspace(-leat, leat, 41) if leat > 0.0 else np.linspace(-HALF_MAP, HALF_MAP, 151)
            m_tl = mr_hw * 0.6 + (3.5 * _noise1(f"{key}|mr|m1", 90.0, tl)) * _smooth(18.0, 45.0, np.abs(tl))
            mr_line = [
                (float(wu + m * nx_w + t * tx_w), float(wv + m * nz_w + t * tz_w))
                for m, t in zip(m_tl, tl)
            ]
            if f.get("stamped_mill"):
                # THE WATER ONLY WHERE THE BED IS DUG (review 2026-11-01). The bed above fades to nothing across the
                # approach road and over the leat's last 5 m, but the water line ran the whole length: wild/water.ts
                # puts a creek's surface at max(min(level, bank - 0.05), bed + 0.06), so over un-dug ground the water
                # climbed onto the track and the grass as a floating sheet. Keep the contiguous stretch about the
                # wheel (t = 0) whose bed (the grid as sculpted just now) lies under the race's level.
                bed_y = _sample(h, [q[0] for q in mr_line], [q[1] for q in mr_line])
                dug = bed_y <= race_lvl - 0.05
                k0 = int(np.argmin(np.abs(tl)))
                if dug[k0]:
                    k_lo = k_hi = k0
                    while k_lo > 0 and dug[k_lo - 1]:
                        k_lo -= 1
                    while k_hi < len(dug) - 1 and dug[k_hi + 1]:
                        k_hi += 1
                    mr_line = mr_line[k_lo:max(k_hi, min(k_lo + 1, len(dug) - 1)) + 1]
            notes.setdefault("creeks", []).append({
                "line": mr_line,
                "width": mr_w,
                "hw": mr_hw,
                "level": race_lvl,
                "flow": (round(tx_w, 4), round(tz_w, 4)),
                "D": D_mr,
            })
        return h

    if kind == "Mine Shaft" and f.get("landmark") is not None:
        lm = f["landmark"]
        ddx, ddz = lm["door_dir"]
        ablock = next((b for b in lm["massing"] if b.get("shape") == "adit"), None)
        if ablock is not None:
            au, av = float(ablock["x"]) - cx, float(ablock["z"]) - cz
            aw = float(ablock["w"])
            ah = float(ablock["h"])
            adepth = float(ablock["depth"])
            # s_a runs into the hillside (+EZ = -door_dir) from the adit portal; t_a runs across.
            s_a = (U - au) * (-ddx) + (V - av) * (-ddz)
            t_a = (U - au) * (-ddz) - (V - av) * (-ddx)
            b_house = next((b for b in lm["massing"] if b.get("shape") == "box"), None)
            house_s = 1.0
            if b_house is not None:
                ht = (float(b_house["x"]) - cx - au) * (-ddz) - (float(b_house["z"]) - cz - av) * (-ddx)
                house_s = 1.0 if ht >= 0.0 else -1.0
            t_toward_house = t_a * house_s
            w_lat = np.where(
                t_toward_house >= 0.0,
                1.0 - _smooth(aw * 0.5 + 0.2, aw * 0.5 + 1.3, t_toward_house),
                1.0 - _smooth(aw * 0.5 + 2.5, aw * 0.5 + 7.5, -t_toward_house),
            )
            w_long = _smooth(0.2, 2.0, s_a) * (1.0 - _smooth(adepth + 3.0, adepth + 12.0, s_a))
            w_rd = _smooth(2.2, 4.5, line_d)
            w_bank = w_lat * w_long * w_rd
            y_bank = (ah + 1.8) * _smooth(0.0, 2.2, s_a)
            h = h * (1.0 - w_bank) + np.maximum(h, y_bank) * w_bank
        # Ensure the downhill sector where the spoil heap stands is lower than the shaft pad (y = 0).
        hf_b = next((b for b in lm["massing"] if b.get("shape") == "headframe"), lm["massing"][0])
        hu, hv = float(hf_b["x"]) - cx, float(hf_b["z"]) - cz
        dh_x, dh_z = _dir(float(f["tilt"][1]))
        s_dh = (U - hu) * dh_x + (V - hv) * dh_z
        t_dh = (U - hu) * (-dh_z) + (V - hv) * dh_x
        w_dh = (
            _smooth(15.0, 21.0, s_dh)
            * (1.0 - _smooth(48.0, 62.0, s_dh))
            * (1.0 - _smooth(36.0, 48.0, np.abs(t_dh)))
            * _smooth(14.0, 18.0, R)
            * _smooth(4.0, 7.5, line_d)
        )
        y_dh_cap = -0.6 - 0.04 * np.clip(s_dh - 16.0, 0.0, 35.0)
        h = h * (1.0 - w_dh) + np.minimum(h, y_dh_cap) * w_dh
        return h

    if kind == "Alpine Cabin" and f.get("landmark") is not None:
        lm = f["landmark"]
        b_lt = next((b for b in lm["massing"] if b.get("shape") == "lean_to"), None)
        if b_lt is not None and b_lt.get("low_dir"):
            ldx, ldz = float(b_lt["low_dir"][0]), float(b_lt["low_dir"][1])
            lu, lv = float(b_lt["x"]) - cx, float(b_lt["z"]) - cz
            s_up = (U - lu) * ldx + (V - lv) * ldz
            t_up = (U - lu) * (-ldz) + (V - lv) * ldx
            w_up = (
                _smooth(2.5, 6.0, s_up)
                * (1.0 - _smooth(24.0, 38.0, s_up))
                * (1.0 - _smooth(10.0, 20.0, np.abs(t_up)))
                * _smooth(12.0, 16.0, R)
                * _smooth(3.5, 6.0, line_d)
            )
            y_up = (1.8 + 0.12 * np.clip(s_up - 2.5, 0.0, 20.0)) * _smooth(2.5, 7.0, s_up)
            h = h * (1.0 - w_up) + np.maximum(h, y_up) * w_up
        return h

    site = f.get("site")
    if site is None:
        return h
    pad_r = float(site["pad_r"])

    if kind == "Quarry":
        tiers = 2 + (_seed(f"{key}|qface|tiers") % 3)
        tier_h = round(3.2 + 1.6 * _unit(f"{key}|qface|th"), 2)
        tier_d = round(4.4 + 3.2 * _unit(f"{key}|qface|td"), 2)
        w_face = round(27.0 + 16.0 * _unit(f"{key}|qface|w"), 2)
        s0 = pad_r + 2.5
        s_end = s0 + tiers * tier_d
        brg = _pick_setpiece_bearing(f, roads, paths, s0 - 1.5, s_end + 10.0, w_face * 0.5 + 5.0)
        site["face"] = {
            "bearing": brg,
            "w": w_face,
            "tiers": int(tiers),
            "tier_h": tier_h,
            "tier_d": tier_d,
        }
        fx, fz = _dir(brg)
        rx_u, rz_u = -fz, fx
        S = U * fx + V * fz
        T = U * rx_u + V * rz_u
        hw = w_face * 0.5
        top_h = tiers * tier_h

        # 1. Raise the land behind the face into a hillside (15-30 m over 80-120 m along bearing), blending on sides/back.
        s_crest = 88.0 + 24.0 * _unit(f"{key}|qhill|s")
        hill_h = max(16.5, min(29.0, top_h + 6.5 + 4.5 * _unit(f"{key}|qhill|h")))
        u_front = _smooth(pad_r + 0.5, s_end, S) ** 0.78
        u_back = 0.22 * np.clip((S - s_end) / max(s_crest - s_end, 1.0), 0.0, 1.0) + 0.78 * _smooth(s_end, s_crest, S)
        side_sh = (
            0.38 * tier_h
            * _smooth(s0 - 1.5, s0 + 2.5, S)
            * (1.0 - _smooth(s_end - 2.5, s_end + 2.0, S))
            * _smooth(hw - 0.5, hw + 1.5, np.abs(T))
            * (1.0 - _smooth(hw + 12.0, hw + 28.0, np.abs(T)))
        )
        hill_und = (
            (0.75 * _noise2(f"{key}|qhill|n1", 36.0) + 0.35 * _noise2(f"{key}|qhill|n2", 15.0))
            * _smooth(s_end + 4.0, s_end + 16.0, S)
        )
        y_hill = top_h * u_front + (hill_h - top_h) * u_back + side_sh + hill_und
        t_wob = 5.5 * _noise1(f"{key}|qhill|tw", 65.0, S)
        s_wob = 6.0 * _noise1(f"{key}|qhill|sw", 65.0, T)
        w_hill_s = _smooth(pad_r + 0.4, pad_r + 2.2, S) * (1.0 - _smooth(s_crest + s_wob, s_crest + 52.0 + s_wob, S))
        w_hill_t = 1.0 - _smooth(hw + 14.0, hw + 62.0, np.abs(T) + t_wob)
        w_pad = _smooth(pad_r + 0.4, pad_r + 1.4, R)
        w_rd_hill = _smooth(3.5, 12.0, line_d)
        w_hill = w_hill_s * w_hill_t * w_pad * w_rd_hill
        h = h * (1.0 - w_hill) + np.maximum(h, y_hill) * w_hill

        # 2. Cut the benches DOWN into the hillside: analytical 0.6 m smoothstep risers, flat floor at y = 0, cut side walls.
        y_pit = np.zeros_like(h)
        for k in range(tiers):
            sk = s0 + k * tier_d
            y_pit = y_pit + tier_h * _smooth(sk, sk + 0.6, S)
        w_pit_s = _smooth(pad_r + 0.3, pad_r + 1.2, S) * (1.0 - _smooth(s_end - 0.3, s_end + 0.5, S))
        w_pit_t = 1.0 - _smooth(hw - 0.3, hw + 0.5, np.abs(T))
        w_rd = _smooth(3.5, 6.0, line_d)
        w_pit = w_pit_s * w_pit_t * w_pad * w_rd
        h = h * (1.0 - w_pit) + y_pit * w_pit
        notes["site_rock_mask"] = (w_pit > 0.05) | (
            (w_hill > 0.25) & (S >= s0 - 2.0) & (S <= s_end + 10.0) & (np.abs(T) <= hw + 10.0)
        )
        return h

    if kind == "Cave Entrance":
        cw = round(4.6 + 2.0 * _unit(f"{key}|cave|w"), 2)
        ch = round(3.3 + 1.4 * _unit(f"{key}|cave|h"), 2)
        cdepth = round(6.5 + 3.0 * _unit(f"{key}|cave|d"), 2)
        rock_h = round(10.2 + 3.2 * _unit(f"{key}|cave|rock_h"), 2)
        s_cave = pad_r + 1.5
        brg = _pick_setpiece_bearing(
            f, roads, paths, s_cave - cdepth * 0.5 - 1.5, s_cave + cdepth + 16.0, cw * 0.5 + 12.0
        )
        fx, fz = _dir(brg)
        rx_u, rz_u = -fz, fx
        cu, cv = s_cave * fx, s_cave * fz
        cave_yaw = round((brg + 180.0) % 360.0, 2)
        site["cave"] = {
            "x": round(cx + cu, 2),
            "z": round(cz + cv, 2),
            "yaw": cave_yaw,
            "w": cw,
            "h": ch,
            "depth": cdepth,
        }
        S = U * fx + V * fz
        T = U * rx_u + V * rz_u
        hw_m = cw * 0.5

        # Level the threshold right in front of the cave mouth so its floor stands at y = 0.
        w_thresh = (
            _smooth(pad_r - 1.0, pad_r + 0.2, S)
            * (1.0 - _smooth(s_cave - 0.1, s_cave + 0.4, S))
            * (1.0 - _smooth(hw_m + 0.3, hw_m + 1.8, np.abs(T)))
            * _smooth(3.5, 6.0, line_d)
        )
        h = h * (1.0 - w_thresh)

        # Outcrop plan: jutting rock shoulders either side of the mouth, sheer 8-15 m face, broken top,
        # gentle convex talus apron at the foot, and 28-36 m blend into the land behind.
        sh_offset = hw_m + 4.6
        sh_l = np.exp(-((T + sh_offset) / 3.6) ** 2)
        sh_r = np.exp(-((T - sh_offset) / 3.6) ** 2)
        sh_both = sh_l + sh_r
        w_mouth = 1.0 - _smooth(hw_m - 0.2, hw_m + 1.4, np.abs(T))
        wing_wob = 1.8 * _noise1(f"{key}|cave|fwob", 14.0, T)
        s_wing = s_cave + 1.4 - 2.1 * sh_both + 0.22 * np.maximum(0.0, np.abs(T) - (hw_m + 7.5)) + wing_wob * (1.0 - w_mouth)
        s_face = np.maximum(pad_r + 0.9, w_mouth * s_cave + (1.0 - w_mouth) * s_wing)
        dS = S - s_face

        face_rise = 0.86 * _smooth(0.0, 1.5, dS) + 0.14 * _smooth(1.7, 2.8, dS)
        probe_d = np.hypot(S - (s_cave + cdepth * 0.6), T)
        w_brk = _smooth(1.5, 4.0, probe_d) * _smooth(1.4, 3.0, dS)
        top_brk = (
            1.35 * _noise2(f"{key}|cave|tb1", 9.0)
            + 0.65 * _noise2(f"{key}|cave|tb2", 4.5)
            + 0.75 * np.sin(T / 3.4 + _unit(f"{key}|cave|tph") * 2.0 * math.pi)
        ) * w_brk
        sh_crown = 1.25 * sh_both * _smooth(0.8, 2.2, dS) * (1.0 - _smooth(cdepth + 2.0, cdepth + 10.0, dS))
        y_outcrop = (rock_h + top_brk + sh_crown) * face_rise

        w_ap = 6.5
        u_ap = np.clip((dS + w_ap) / w_ap, 0.0, 1.0)
        w_ap_lat = _smooth(hw_m + 0.4, hw_m + 2.0, np.abs(T)) * (1.0 - _smooth(hw_m + 15.0, hw_m + 22.0, np.abs(T)))
        y_talus = 1.65 * (u_ap ** 0.75) * (1.0 - _smooth(-0.2, 0.8, dS)) * w_ap_lat

        back_len = 28.0 + 8.0 * _unit(f"{key}|cave|blen")
        s_crown_end = s_cave + cdepth + 3.5
        s_back_wob = 4.0 * _noise1(f"{key}|cave|bwob", 22.0, T)
        w_s_rock = _smooth(-0.2, 0.3, dS) * (1.0 - _smooth(s_crown_end, s_crown_end + back_len + s_back_wob, S))
        w_s_tal = _smooth(-w_ap, -w_ap + 1.5, dS) * (1.0 - _smooth(0.2, 1.0, dS)) * w_ap_lat
        t_reach = hw_m + 15.0 + 6.0 * _smooth(s_cave, s_crown_end + 15.0, S) + 3.0 * _noise1(f"{key}|cave|twob", 20.0, S)
        w_t = 1.0 - _smooth(t_reach - 6.0, t_reach + 6.0, np.abs(T))
        w_pad = _smooth(pad_r + 0.4, pad_r + 1.3, R)
        w_rd = _smooth(3.5, 8.0, line_d)
        w_c = np.maximum(w_s_rock, w_s_tal) * w_t * w_pad * w_rd
        y_comb = y_outcrop * w_s_rock + y_talus
        h = h * (1.0 - w_c) + y_comb * w_c
        notes["talus"] = notes.get("talus", np.zeros(h.shape, dtype=bool)) | (
            (dS >= -w_ap) & (dS <= 0.5) & (np.abs(T) >= hw_m + 1.2) & (np.abs(T) <= hw_m + 18.0)
        )
        notes["site_rock_mask"] = ((w_s_rock * w_t * w_pad * w_rd) > 0.05) | (w_thresh > 0.05)
        return h

    if kind == "Griffon's Peak":
        peak_h = round(12.0 + 4.5 * _unit(f"{key}|peak|h"), 2)
        eyrie_r = round(2.3 + 1.0 * _unit(f"{key}|peak|er"), 2)
        s_foot = pad_r + 2.0
        r_flat = eyrie_r + 1.75
        L_scr = max(32.0, round(peak_h * 2.25, 1))
        W_steep = 8.0
        d_peak = s_foot + L_scr + r_flat
        brg = _pick_setpiece_bearing(
            f, roads, paths, s_foot - 1.5, d_peak + eyrie_r + W_steep + 8.0, eyrie_r + W_steep + 8.0
        )
        fx, fz = _dir(brg)
        rx_u, rz_u = -fz, fx
        pu, pv = d_peak * fx, d_peak * fz
        site["peak"] = {
            "x": round(cx + pu, 2),
            "z": round(cz + pv, 2),
            "h": peak_h,
            "eyrie_r": eyrie_r,
        }
        q_s = (U - pu) * fx + (V - pv) * fz
        q_t = (U - pu) * rx_u + (V - pv) * rz_u
        r_p = np.hypot(q_s, q_t)
        theta = np.arctan2(q_t, q_s)

        # 3 rock buttresses/lobes on the non-scramble sides with gullies between and broken 1.5-3 m ledges.
        th1 = 0.10 * (_unit(f"{key}|pk|b1") - 0.5)
        th2 = 0.50 * math.pi + 0.10 * (_unit(f"{key}|pk|b2") - 0.5)
        th3 = -0.50 * math.pi + 0.10 * (_unit(f"{key}|pk|b3") - 0.5)
        lobe1 = np.exp(-((theta - th1) / 0.36) ** 2)
        lobe2 = np.exp(-((theta - th2) / 0.36) ** 2)
        lobe3 = np.exp(-((theta - th3) / 0.36) ** 2)
        lobe_w = np.clip(lobe1 + lobe2 + lobe3, 0.0, 1.0)
        gully1 = np.exp(-((theta - 0.25 * math.pi) / 0.16) ** 2)
        gully2 = np.exp(-((theta + 0.25 * math.pi) / 0.16) ** 2)
        gully_w = np.clip(gully1 + gully2, 0.0, 1.0)

        d_rim = np.maximum(0.0, r_p - r_flat)
        upper_drop = (0.64 + 0.12 * gully_w) * peak_h * _smooth(0.0, 2.2, d_rim)
        ldg_wob = 0.7 * _noise1(f"{key}|pk|lwob", 8.0, theta * 10.0)
        d_ldg = d_rim + ldg_wob
        step1_h = (2.1 + 0.6 * _unit(f"{key}|pk|s1")) * (0.45 + 0.55 * lobe_w)
        step2_h = (1.8 + 0.7 * _unit(f"{key}|pk|s2")) * lobe_w
        ledge1_drop = step1_h * _smooth(3.2, 4.1, d_ldg)
        ledge2_drop = step2_h * _smooth(5.6, 6.6, d_ldg)
        rem_h = np.maximum(0.0, peak_h - upper_drop - ledge1_drop - ledge2_drop)
        r_tail = 8.2 + 5.0 * lobe_w - 2.0 * gully_w
        tail_drop = rem_h * _smooth(4.5, r_tail, d_rim)
        rim_jagged = (
            0.55 * (0.5 + 0.5 * np.sin(7.0 * theta + _unit(f"{key}|pk|jph") * 6.28))
            * _smooth(r_flat + 0.05, r_flat + 0.35, r_p)
            * (1.0 - _smooth(r_flat + 0.65, r_flat + 1.25, r_p))
            * (1.0 - _smooth(0.65 * math.pi, 0.85 * math.pi, np.abs(theta)))
        )
        y_cliff = np.clip(peak_h - upper_drop - ledge1_drop - ledge2_drop - tail_drop + rim_jagged, 0.0, peak_h + 0.6)

        # Stepped scramble ramp on the site side (q_s < 0) with max slope <= 1 in 1.5.
        u_scr = np.clip((-q_s - r_flat) / L_scr, 0.0, 1.0)
        tau = 1.0 - u_scr
        n_steps = 5.0
        tau_stepped = tau - (0.30 / (2.0 * math.pi * n_steps)) * np.sin(2.0 * math.pi * n_steps * tau)
        y_scr_center = peak_h * np.clip(tau_stepped, 0.0, 1.0)
        hw_scr = eyrie_r + 1.1 + 2.4 * u_scr
        d_side = np.maximum(0.0, np.abs(q_t) - hw_scr)
        scr_side_step = 2.0 * _smooth(1.0, 2.0, d_side) + 2.2 * _smooth(3.2, 4.3, d_side)
        y_scr = np.maximum(0.0, y_scr_center * (1.0 - _smooth(1.8, 6.8, d_side)) - scr_side_step * _smooth(0.2, 1.2, d_side))

        w_scr_ang = _smooth(0.68 * math.pi, 0.84 * math.pi, np.abs(theta)) * _smooth(-r_flat - 0.5, -r_flat + 1.0, -q_s)
        y_knoll = np.where(r_p <= r_flat, peak_h, y_scr * w_scr_ang + y_cliff * (1.0 - w_scr_ang))

        rho_cliff = d_rim / (r_tail + 2.5)
        rho_scr = np.hypot(np.maximum(0.0, u_scr - 0.04), d_side / 6.8)
        rho = np.where(w_scr_ang > 0.5, rho_scr, rho_cliff)
        w_k = (
            (1.0 - _smooth(0.98, 1.22, rho))
            * _smooth(pad_r + 0.5, pad_r + 1.8, R)
            * _smooth(3.5, 6.0, line_d)
        )
        h = h * (1.0 - w_k) + y_knoll * w_k
        notes["site_rock_mask"] = w_k > 0.05
        return h

    return h


def _stamp_cove_path(h, cove_pts, U, V, coast_dir=None):
    """Stamp a switchback ledge (2.5-3.5 m wide, flat across, uphill cut face, downhill open drop) along
    `cove_pts` from the cliff top down to y = 0 in the cove, with flat turn landings, every leg's terrain
    slope strictly <= 1 in 3, a gentle notch (never > 1.5 m below terrain 3 m to either side) on the first
    leg, and the cliff behind the cave mouth left intact."""
    from scipy.spatial import cKDTree
    if len(cove_pts) < 2:
        return h
    y_top = max(12.0, float(_sample(h, [cove_pts[0][0]], [cove_pts[0][1]])[0]))
    y1_nat = float(_sample(h, [cove_pts[1][0]], [cove_pts[1][1]])[0])
    y_1 = max(y_top - 1.0, min(y_top - 0.4, y1_nat))
    n_pts = len(cove_pts)
    seg_lens = [
        math.hypot(x1 - x0, z1 - z0)
        for (x0, z0), (x1, z1) in zip(cove_pts[:-1], cove_pts[1:])
    ]
    v_y = [0.0] * n_pts
    v_y[0] = y_top
    if n_pts >= 4:
        v_y[1] = y_1
        n_mid = n_pts - 2  # index of (0.0, 0.0) in the cove
        # Segments 1..n_mid-1 descend from y_1 to 0.0: short turn landings drop gently (grade 0.04),
        # cove shingle approach drops gently (<= 2.0 m), and long cliff-face traverses share the rest.
        drops = [0.0] * n_mid
        fixed_drop = 0.0
        trav_len = 0.0
        for s_i in range(1, n_mid):
            sl_i = seg_lens[s_i]
            if s_i == n_mid - 1:
                d_i = min(2.0, 0.13 * sl_i)
                drops[s_i] = d_i
                fixed_drop += d_i
            elif sl_i < 10.0:
                d_i = 0.04 * sl_i
                drops[s_i] = d_i
                fixed_drop += d_i
            else:
                trav_len += sl_i
        rem_drop = max(0.0, y_1 - fixed_drop)
        for s_i in range(1, n_mid):
            if seg_lens[s_i] >= 10.0 and s_i < n_mid - 1:
                drops[s_i] = rem_drop * (seg_lens[s_i] / max(1.0, trav_len))
        cur_y = y_1
        for s_i in range(1, n_mid):
            cur_y = max(0.0, cur_y - drops[s_i])
            v_y[s_i + 1] = cur_y
        v_y[n_mid] = 0.0
    dense_p, dense_y = [], []
    leg0_p, leg0_y = [], []
    for s_i, ((x0, z0), (x1, z1), y0, y1) in enumerate(zip(cove_pts[:-1], cove_pts[1:], v_y[:-1], v_y[1:])):
        seg_len = max(1e-6, seg_lens[s_i])
        steps = max(2, int(math.ceil(seg_len / 0.20)))
        for k in range(steps + 1):
            fr = k / steps
            px = x0 + (x1 - x0) * fr
            pz = z0 + (z1 - z0) * fr
            py = y0 + (y1 - y0) * fr
            dense_p.append((px, pz))
            dense_y.append(py)
            if s_i == 0:
                leg0_p.append((px, pz))
                leg0_y.append(py)
    P = np.asarray(dense_p, dtype=np.float64)
    T = np.asarray(dense_y, dtype=np.float64)
    tree = cKDTree(P)
    cells = np.stack([U.ravel(), V.ravel()], axis=1)
    d, idx = tree.query(cells, k=1, distance_upper_bound=3.6)
    hit = np.isfinite(d)
    out = h.ravel().copy()
    ii = idx[hit]
    # Flat ledge 2.5-3.5 m wide (r_flat = 1.80 m on the 1 m grid gives ~3.0 m flat width), with a steep cut
    # face on the uphill side and open drop on the downhill side.
    w = 1.0 - _smooth(1.80, 3.40, d[hit])
    nat = out[hit]
    if coast_dir is not None:
        # BETWEEN TWO LEGS (bug 10-29, the saw teeth): the ledge's soft edge blended toward the natural cliff,
        # which between two legs stands far above both, so spikes of it rose between the beds. Seaward of a leg
        # the ground never stands above that leg's bed; landward of one, where a higher leg lies within 4.5 m,
        # never above the higher bed. Between two legs there is then one riser (wild/highground builds it).
        cx_, cz_ = float(coast_dir[0]), float(coast_dir[1])
        hc = cells[hit]
        seaward = ((hc[:, 0] - P[ii, 0]) * cx_ + (hc[:, 1] - P[ii, 1]) * cz_) > 0.0
        top = T[ii].copy()
        land = np.flatnonzero(~seaward)
        if land.size:
            near = tree.query_ball_point(hc[land], r=4.5)
            for k_, js in zip(land, near):
                if js:
                    t_hi = float(T[js].max())
                    top[k_] = t_hi if t_hi > T[ii[k_]] + 0.8 else np.inf
        nat = np.minimum(nat, top)
    out[hit] = nat * (1.0 - w) + T[ii] * w
    if leg0_p:
        # Gentle notch where the first leg leaves the cliff top: never a trench > 1.5 m below terrain 3 m to either side.
        P0 = np.asarray(leg0_p, dtype=np.float64)
        T0 = np.asarray(leg0_y, dtype=np.float64)
        d0, idx0 = cKDTree(P0).query(cells, k=1, distance_upper_bound=6.2)
        hit0 = np.isfinite(d0)
        t0_v = T0[idx0[hit0]]
        cap_w = 1.0 - _smooth(4.0, 6.2, d0[hit0])
        capped = np.minimum(out[hit0], t0_v + 0.90)
        out[hit0] = out[hit0] * (1.0 - cap_w) + capped * cap_w
    out = out.reshape(h.shape)
    for (vx, vz), vy in zip(cove_pts, v_y):
        gx = vx + HALF_MAP - 0.5
        gz = vz + HALF_MAP - 0.5
        j0 = max(0, min(SIDE - 1, int(math.floor(gx))))
        i0 = max(0, min(SIDE - 1, int(math.floor(gz))))
        for di in (0, 1):
            for dj in (0, 1):
                ii_ = min(SIDE - 1, i0 + di)
                jj_ = min(SIDE - 1, j0 + dj)
                out[ii_, jj_] = vy
    return out


def build(conn, host_id, hidden=None):
    """(heights float32 [600, 600], wild_layout, terrain) for one host. Pure of the disk."""
    f = facts(conn, host_id, hidden=hidden)
    hidden = f["_hidden"]
    cx, cz = f["center"]
    U, V = _grid()
    h, R = _natural(f, U, V)
    a, gx, gz = _far_plane(h, U, V, R)
    far = a + gx * U + gz * V
    w = _smooth(BLEND_IN, BLEND_OUT, R)
    h = h * (1.0 - w) + far * w
    notes = {}
    center_keep_r = max(28.0, float(f["site"]["clear_r"]) + 16.0) if f["site"] is not None else 28.0
    keep = [(0.0, 0.0, center_keep_r)]
    if f["landmark"]:
        bc = (f["landmark"]["centre"][0] - cx, f["landmark"]["centre"][1] - cz)
        keep.append((bc[0], bc[1], 30.0))
    for r_raw in _local_roads(conn, f, hidden=hidden):
        rw = r_raw["w"] * 0.5 + 5.0
        for rx, rz in r_raw["pts"][::3]:
            keep.append((rx, rz, rw))
    notes["keep"] = keep
    if f["biome"] in LOWLAND:
        h = _lowland(f, h, U, V, notes)
        a, gx, gz = _far_plane(h, U, V, R)
    if f["coast"]:
        h = _coast(f, h, U, V, notes)
    if f["river"]:
        h = _river(f, h, U, V, notes)
    if f["biome"] in HIGH:
        h = _mountain(f, h, U, V, notes)
        a, gx, gz = _far_plane(h, U, V, R)
    # THE DATUM AGAIN: a floodplain or a coast's ramp may have moved the ground under the centre; the pad (or the
    # median ground height inside site['pad_r']) is y = 0, so everything (and every water level with it) is moved
    # by the same amount.
    if f["site"] is not None:
        shift = float(np.median(h[R <= float(f["site"]["pad_r"])]))
    else:
        shift = float(h[SIDE // 2, SIDE // 2]) + _stilt_h(f)
    if f.get("bank_mill") and "river" in notes:
        # A RIVERSIDE WATERMILL: the river's water stands at the level the plan hung the wheel for (hub - R + 0.42,
        # a pad-relative number, the gear floor being y = 0), so the wheel's lowest buckets are 0.42 m under it. The
        # floodplain bench is level-relative (about a metre above the water) and the pad is y = 0 about the wheel's
        # level + 0.5..1.1, so the ground the building stands on needs hardly any grading.
        shift = float(notes["river"]["level"]) - float(f["bank_mill"]["level"])
    if abs(shift) > 1e-9:
        h -= shift
        a -= shift
        if "sea_level" in notes:
            notes["sea_level"] -= shift
        if "river" in notes:
            notes["river"]["level"] -= shift
        for lg in notes.get("lagoons", []):
            lg["level"] -= shift
        for cr in notes.get("creeks", []):
            cr["level"] -= shift
        for bc in notes.get("braid_channels", []):
            bc["level"] -= shift
        for bi in notes.get("braid_islands", []):
            bi["base"] = bi["base"] - shift
    fp_local = _pad(f, h, U, V, notes) if f["site"] is None else None
    _site_pad(f, h, U, V, notes)
    roads, paths, arrivals = _roads_and_track(conn, f, h, notes, fp_local if f["landmark"] else None, hidden=hidden)
    if f["fen"]:
        h = _fen(f, h, U, V, notes, keep, roads + paths)
    if f["biome"] in HIGH:
        h = _grade_high_roads(f, h, roads, U, V)
    if notes.get("braid_islands"):
        _drop_crossing_islands(h, notes, roads + paths)
    h = _stamp(h, roads)
    if f["site"] is None:
        _pad(f, h, U, V, notes)          # the track's bed meets the pad; the pad itself stays level at y = 0
    if notes.get("cove_path"):
        h = _stamp_cove_path(h, notes["cove_path"], U, V, notes.get("coast_dir"))
    lines = roads + paths
    line_d = _distance_to_lines(lines, U, V, 40.0)
    h = _sculpt_high_kinds(f, h, U, V, notes, roads, paths, line_d)
    widths = [(r, r["w"]) for r in lines]

    def road_w_at(u, v):
        best, bw = None, PATH_W
        for r, wd in widths:
            for x, z in r["pts"][::3]:
                d = math.hypot(u - x, v - z)
                if best is None or d < best:
                    best, bw = d, wd
        return bw

    _sculpt_site(f, h, U, V, notes, line_d, road_w_at)
    rocks = _rocks(f, h, U, V, notes, line_d, fp_local if f["landmark"] else None)
    if f["site"] is not None:
        pad_r = float(f["site"]["pad_r"])
        clear_r = float(f["site"]["clear_r"])
        s_mask = notes.get("site_rock_mask")
        rocks = [
            r for r in rocks
            if math.hypot(r["x"], r["z"]) - r["r"] > (clear_r if r.get("kind") in ("stack", "shelf") else pad_r)
            and (s_mask is None or not bool(s_mask[
                min(SIDE - 1, max(0, int(r["z"] + HALF_MAP))),
                min(SIDE - 1, max(0, int(r["x"] + HALF_MAP))),
            ]))
        ]
    stands = _stands(f, h, U, V, notes, line_d, road_w_at)

    def L(p):
        return [round(p[0] + cx, 2), round(p[1] + cz, 2)]

    water = []
    sea_level = None
    if f["coast"]:
        sea_level = round(notes["sea_level"], 2)
        kind = "lake" if f["coast"]["kind"] == "lake" else "sea"
        for poly in notes["sea_poly"]:
            water.append({"kind": kind, "level": sea_level, "poly": [L(p) for p in poly], "line": None,
                          "width": None, "flow": None})
    if "river" in notes:
        rv = notes["river"]
        line = [L(p) for piece in _clip_lines(rv["line"]) for p in piece]
        fords = []
        bridges = []
        from shapely.geometry import LineString
        rl = LineString(rv["line"])
        for r in roads:
            x = rl.intersection(LineString(r["pts"]))
            rk = _river_kind(f, r["cls"], notes)
            for g in getattr(x, "geoms", [x]):
                if not g.is_empty and g.geom_type == "Point":
                    if rk in ("timber", "stone"):
                        # (X1) a bridge, bank to bank along the road (its two ends a hw + 3 m off the line)
                        dl = LineString(r["pts"])
                        s0 = dl.project(g)
                        a_, b_ = _bridge_ends(f, dl, s0, rv["D"], rv["hw"])
                        bridges.append({"kind": rk, "a": L((a_.x, a_.y)), "b": L((b_.x, b_.y)), "w": r["w"]})
                    else:
                        fords.append(L((g.x, g.y)))
        water.append({"kind": "river", "level": round(rv["level"], 2), "poly": None, "line": line,
                      "width": round(rv["width"], 2), "flow": [round(rv["flow"][0], 4), round(rv["flow"][1], 4)],
                      "fords": fords, **({"bridges": bridges} if bridges else {}),
                      **({"islands": [[L(q) for q in b_["poly"]] for b_ in notes["braid_islands"]]}
                         if notes.get("braid_islands") else {})})
    for lg in notes.get("lagoons", []):
        water.append({"kind": "lake", "level": round(lg["level"], 2), "poly": [L(q) for q in lg["poly"]],
                      "line": None, "width": None, "flow": None})
    for cr in notes.get("creeks", []) + notes.get("braid_channels", []):
        c_line = [L(p) for piece in _clip_lines(cr["line"]) for p in piece]
        if len(c_line) < 2:
            continue
        c_fords = []
        c_bridges = []
        from shapely.geometry import LineString
        cl = LineString(cr["line"])
        for r in roads:
            x = cl.intersection(LineString(r["pts"]))
            # (PLAN_CT2 X3 follow-up) a creek or a braid's side channel is crossed by the same rule as the main river,
            # by ITS OWN width: a narrow creek stays a ford, a 28 m side channel gets the bridge the main one has
            ck = None
            if int(f.get("crossing_rule") or 0) >= 2:
                from db.crossings import crossing_kind
                ck = crossing_kind(float(cr["width"]), "kings" if r["cls"] == "kings" else "local")
            for g in getattr(x, "geoms", [x]):
                if not g.is_empty and g.geom_type == "Point":
                    if ck in ("timber", "stone"):
                        dl = LineString(r["pts"])
                        s0 = dl.project(g)
                        hw_c = float(cr["width"]) / 2.0
                        a_, b_ = _bridge_ends(f, dl, s0, cr["D"], hw_c) if "D" in cr else (
                            dl.interpolate(max(0.0, s0 - hw_c - 3.0)), dl.interpolate(s0 + hw_c + 3.0))
                        c_bridges.append({"kind": ck, "a": L((a_.x, a_.y)), "b": L((b_.x, b_.y)), "w": r["w"]})
                    else:
                        c_fords.append(L((g.x, g.y)))
        water.append({"kind": "river", "level": round(cr["level"], 2), "poly": None, "line": c_line,
                      "width": round(cr["width"], 2), "flow": [round(cr["flow"][0], 4), round(cr["flow"][1], 4)],
                      "fords": c_fords, **({"bridges": c_bridges} if c_bridges else {})})
    for p in notes.get("pools", []):
        water.append({"kind": "fen", "level": round(p["level"], 2), "poly": [L(q) for q in p["poly"]], "line": None,
                      "width": None, "flow": None})
    lm = f["landmark"]
    landmark = None
    ferry_rope = None
    if lm:
        if f["kind"] == "Ferry Crossing" and "river" in notes:
            r_blk = next((b for b in lm["massing"] if b.get("shape") == "raft"), None)
            if r_blk is not None:
                rx, rz = float(r_blk["x"]), float(r_blk["z"])
                ru, rv_u = rx - cx, rz - cz
                ddx, ddz = lm["door_dir"]
                rv_note = notes["river"]
                s_raft = ru * ddx + rv_u * ddz
                k_near = (f["river"]["dist"] - rv_note["hw"] - 2.5) - s_raft
                k_far = (f["river"]["dist"] + rv_note["hw"] + 2.5) - s_raft
                ferry_rope = [
                    [round(rx + k_near * ddx, 2), round(rz + k_near * ddz, 2)],
                    [round(rx + k_far * ddx, 2), round(rz + k_far * ddz, 2)],
                ]
                # The river bends: its edge is not always 2.5 m past the straight-ahead estimate, and a rope end that
                # lands in the water moors the cable to nothing. Walk each end outward until it stands on dry bank.
                from shapely.geometry import LineString as _LS, Point as _Pt, Polygon as _Poly
                _wet_parts = [_LS(w["line"]).buffer(float(w["width"]) * 0.5 + 2.5)
                              for w in water if w["kind"] == "river" and w.get("line")]
                _wet_parts += [_Poly(w["poly"]).buffer(1.5) for w in water
                               if w.get("poly") and len(w["poly"]) >= 3]
                if _wet_parts:
                    from shapely.ops import unary_union as _uu
                    _wet = _uu(_wet_parts)
                    for _i, _k in ((0, k_near), (1, k_far)):
                        _sgn = -1.0 if _i == 0 else 1.0
                        _kk = _k
                        for _ in range(160):
                            if not _wet.contains(_Pt(rx + _kk * ddx, rz + _kk * ddz)):
                                break
                            _kk += _sgn * 0.5
                        ferry_rope[_i] = [round(rx + _kk * ddx, 2), round(rz + _kk * ddz, 2)]
        landmark = {
            "kind": lm["kind"], "yaw": lm["yaw"], "door": [round(lm["door"][0], 2), round(lm["door"][1], 2)],
            "door_dir": [round(lm["door_dir"][0], 4), round(lm["door_dir"][1], 4)],
            "footprint": [[round(x, 2), round(z, 2)] for x, z in lm["footprint"]], "pad_y": 0,
            "massing": lm["massing"], "material": lm["material"],
            "pens": [{"poly": [[round(x, 2), round(z, 2)] for x, z in p["poly"]],
                      "gate": [round(p["gate"][0], 2), round(p["gate"][1], 2)] if p["gate"] else None}
                     for p in lm["pens"]],
            "centre": [round(lm["centre"][0], 2), round(lm["centre"][1], 2)],
            "door_wall": lm["door_wall"], "entrance_room": lm["entrance_room"],
            # (P1 F8: the rooms' wall kit, only for a stamped v2 landmark: see _landmark_local)
            **{k: lm[k] for k in ("kit", "kit_upper") if k in lm},
        }
    far_meta = {"y0": round(a, 3), "grad": [round(gx, 6), round(gz, 6)],
                "raster_elev": None if f["raster_elev"] is None else round(f["raster_elev"], 4),
                "v_scale": V_SCALE, "h_scale": M_PER_UNIT}
    cover = dict(COVER[f["biome"]])
    if f["biome"] in ("Coastline", "Cliffs") and f.get("form") == "salt_marsh":
        cover["reed"] = round(min(1.0, max(cover.get("reed", 0.0), 0.55)), 2)
    elif f["biome"] == "Wetlands" and f.get("form") == "mere":
        cover["reed"] = round(min(1.0, cover.get("reed", 0.7) + 0.15), 2)
    has_lake = any(w["kind"] == "lake" for w in water)
    lake_shore = ("reed", "stony")[_seed(f"{f['point']}|lake_shore") % 2] if has_lake else None
    layout = {
        "version": VERSION, "biome": f["biome"], "kind": f["kind"], "form": f["form"], "lake_shore": lake_shore,
        "center": [round(cx, 3), round(cz, 3)],
        "water_bearing": f["water_bearing"],
        "heart": round(f["heart"], 2), "sea_level": sea_level,
        "snow_line": f["snow_line"],
        "roads": [{"cls": r["cls"], "w": r["w"], "pts": [L(p) for p in r["pts"]]} for r in roads],
        "paths": [{"w": p["w"], "pts": [L(q) for q in p["pts"]], "to": p.get("to")} for p in paths],
        "water": water,
        "cliff": ([L(p) for piece in _clip_lines(notes["cliff_line"]) for p in piece]
                  if notes.get("cliff_line") else None),
        "stands": [dict(s, x=round(s["x"] + cx, 2), z=round(s["z"] + cz, 2)) for s in stands],
        "rocks": [dict(r, x=round(r["x"] + cx, 2), z=round(r["z"] + cz, 2)) for r in rocks],
        "landmark": landmark,
        "ferry_rope": ferry_rope,
        "site": f["site"],
        "silhouettes": _silhouettes(conn, f),
        "cover": cover,
        "arrivals": arrivals,
        "far": far_meta,
    }
    terrain = {"url": heightmap_url(host_id), "side": SIDE, "cell": CELL,
               "origin": [round(cx - HALF_MAP, 3), round(cz - HALF_MAP, 3)], "far": far_meta}
    return h.astype("<f4"), layout, terrain


def _road_min_dist(pts, wx, wy):
    best = None
    for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
        dx, dy = x1 - x0, y1 - y0
        ll = dx * dx + dy * dy
        t = 0.0 if ll < 1e-12 else max(0.0, min(1.0, ((wx - x0) * dx + (wy - y0) * dy) / ll))
        qx, qy = x0 + dx * t, y0 + dy * t
        d = math.hypot(wx - qx, wy - qy)
        if best is None or d < best:
            best = d
    return best


def _hidden_sig(conn, host_id, hidden=None):
    """Sorted hidden site ids that touch `host_id`'s map (hidden children of its point and hidden road
    endpoints near it). Empty on old worlds or when nothing hidden touches the map."""
    if conn is None:
        return []
    if hidden is None:
        from db import sites
        hidden = sites.hidden_ids(conn)
    else:
        hidden = frozenset(hidden)
    if not hidden:
        return []
    from db import open_country as oc
    from db import sites as _sites
    try:
        known_set = _sites.known_ids(_sites._load_finance_state(conn), _sites.player_id(conn))
    except Exception:
        known_set = frozenset()
    touched = set()
    hid_s = str(host_id)
    if hid_s in hidden:
        touched.add(hid_s)
    if hid_s.endswith("_scene") and hid_s[:-6] in hidden:
        touched.add(hid_s[:-6])
    row = _one(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) "
        "WHERE p.type IN $types RETURN p.id, p.x, p.y, s.x, s.y ORDER BY p.id LIMIT 1",
        {"id": host_id, "types": sorted(oc.BIOMES)},
    )
    if row is None:
        return sorted(touched)
    pid, px, py, sx, sy = row
    pid_s = str(pid)
    if pid_s in hidden:
        touched.add(pid_s)
    for (cid,) in _rows(
        conn,
        "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
        {"p": pid_s},
    ):
        cid_s = str(cid)
        if cid_s in hidden:
            touched.add(cid_s)
        elif cid_s in known_set:
            touched.add("known:" + cid_s)   # P7a: a find the player made rebuilds this map at once
    wx = float(sx if sx is not None else (px or 0.0))
    wy = float(sy if sy is not None else (py or 0.0))
    all_roads, _ = _all_roads(conn, hidden=hidden)
    hid_roads = [(a, b, pts) for a, b, _cost, pts in all_roads if a in hidden or b in hidden]
    if hid_roads:
        vis_best = None
        for a, b, _cost, pts in all_roads:
            if a in hidden or b in hidden:
                continue
            d = _road_min_dist(pts, wx, wy)
            if d is not None and (vis_best is None or d < vis_best):
                vis_best = d
                if vis_best <= HIDDEN_ROAD_REACH:
                    break
        cutoff = HIDDEN_ROAD_REACH if (vis_best is not None and vis_best <= HIDDEN_ROAD_REACH) else vis_best
        for a, b, pts in hid_roads:
            d = _road_min_dist(pts, wx, wy)
            if a == pid_s or b == pid_s or (
                d is not None and (d <= HIDDEN_ROAD_REACH or cutoff is None or d <= cutoff + 1e-6)
            ):
                if a in hidden:
                    touched.add(a)
                if b in hidden:
                    touched.add(b)
    return sorted(touched)


def _read_cached_raw(host_id):
    jp, bp = layout_path(host_id), heightmap_path(host_id)
    if not (os.path.exists(jp) and os.path.exists(bp) and os.path.getsize(bp) == SIDE * SIDE * 4):
        return None
    try:
        with open(jp, "r", encoding="utf-8") as fh:
            got = json.load(fh)
        if got.get("version") == VERSION and "terrain" in got and "wild_layout" in got:
            return got
    except (OSError, ValueError, KeyError):
        pass
    return None


def _stale_braid(conn, host_id, wlay):
    """(ct2-braid-islands) A cached braided layout drawn before the river rule's one-channel braid (two or three
    parallel threads) on a river-rule host: rebuilt. A rule-1 host's braid is that shape still, and stays."""
    try:
        wide = [w for w in (wlay.get("water") or ()) if w.get("kind") == "river" and float(w.get("width") or 0) >= 14.0]
        if wlay.get("form") != "braided" or len(wide) < 2:
            return False
        return int(facts(conn, host_id).get("river_rule") or 0) >= 2
    except Exception:
        return False


def cached_map(host_id, conn=None, hidden=None):
    """{"terrain", "wild_layout"} from the disk cache when it is whole, of this VERSION, and its
    hidden-site signature matches the world, else None."""
    raw = _read_cached_raw(host_id)
    if raw is None:
        return None
    c = conn if conn is not None else _live_conn()
    if c is not None:
        try:
            if hidden is None:
                from db import sites
                hidden = sites.hidden_ids(c)
            else:
                hidden = frozenset(hidden)
            hid_s = str(host_id)
            if hid_s in hidden or (hid_s.endswith("_scene") and hid_s[:-6] in hidden):
                return None
            saved_sig = [str(x) for x in (raw.get("hidden_sig") or ())]
            if saved_sig != _hidden_sig(c, host_id, hidden=hidden):
                return None
            if _stale_braid(c, host_id, raw.get("wild_layout") or {}):
                return None
        except Exception:
            if raw.get("hidden_sig"):
                return None
    elif hidden is not None:
        hidden = frozenset(hidden)
        hid_s = str(host_id)
        if hid_s in hidden or (hid_s.endswith("_scene") and hid_s[:-6] in hidden):
            return None
        saved_sig = [str(x) for x in (raw.get("hidden_sig") or ())]
        if any(x not in hidden for x in saved_sig):
            return None
    return {"terrain": raw["terrain"], "wild_layout": raw["wild_layout"]}


def ensure_map(conn, host_id, hidden=None):
    """{"terrain", "wild_layout"} of a wild host: read from the cache, else built and written (the heightmap
    and the layout together; atomically, each by a rename). LookupError for no wild host."""
    import inspect
    fr = inspect.currentframe()
    caller = fr.f_back if fr is not None else None
    stage_branch_kind = None
    stage_branch_sid = None
    if caller is not None and caller.f_code.co_name == "stage_place":
        c_locs = caller.f_locals
        if c_locs.get("mode") == "branch" and c_locs.get("sid"):
            from db.generate_on_demand import ensure_structure_interior
            ensure_structure_interior(conn, c_locs["sid"])
            stage_branch_kind = c_locs.get("canon")
            stage_branch_sid = c_locs.get("sid")
    with _LOCK:
        _remember_conn(conn)
        if hidden is None:
            from db import sites
            hidden = sites.hidden_ids(conn)
        else:
            hidden = frozenset(hidden)
        hid_s = str(host_id)
        sig = None
        got = None
        if hid_s not in hidden and not (hid_s.endswith("_scene") and hid_s[:-6] in hidden):
            raw = _read_cached_raw(host_id)
            if raw is not None:
                sig = _hidden_sig(conn, host_id, hidden=hidden)
                saved_sig = [str(x) for x in (raw.get("hidden_sig") or ())]
                if saved_sig == sig:
                    got = {"terrain": raw["terrain"], "wild_layout": raw["wild_layout"]}
        if got is not None:
            wlay = got.get("wild_layout") or {}
            if _stale_braid(conn, host_id, wlay):
                got = None
            elif stage_branch_kind and (wlay.get("landmark") is None or wlay.get("kind") != stage_branch_kind):
                got = None
            elif wlay.get("landmark") is None:
                if hid_s.endswith("_scene"):
                    b_sids = _rows(
                        conn,
                        "MATCH (p:LocationNode)-[:CONTAINS]->(sc:LocationNode {id: $sc}), "
                        "(p)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                        "WHERE s.type = 'Structure' AND s.id <> $sc AND r.type = 'Room' "
                        "RETURN DISTINCT s.id ORDER BY s.id",
                        {"sc": host_id},
                    )
                    if any(str(r[0]) not in hidden for r in b_sids):
                        got = None
                else:
                    has_rm = _one(
                        conn,
                        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' AND r.id <> $w RETURN r.id ORDER BY r.id LIMIT 1",
                        {"id": host_id, "w": f"{host_id}_open"},
                    )
                    if has_rm is not None:
                        got = None
        if got is not None:
            return got
        jp, bp = layout_path(host_id), heightmap_path(host_id)
        global _STAGE_BRANCH_SID
        prev_sid = _STAGE_BRANCH_SID
        _STAGE_BRANCH_SID = stage_branch_sid
        try:
            h, layout, terrain = build(conn, host_id, hidden=hidden)
        finally:
            _STAGE_BRANCH_SID = prev_sid
        if sig is None:
            sig = _hidden_sig(conn, host_id, hidden=hidden)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        tmp = bp + ".tmp"
        h.tofile(tmp)
        os.replace(tmp, bp)
        tmp = jp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(
                {"version": VERSION, "host": host_id, "hidden_sig": sig, "terrain": terrain, "wild_layout": layout},
                fh,
            )
        os.replace(tmp, jp)
        print(f"[wild_map] {host_id}: {layout['biome']}/{layout['kind']}, {len(layout['roads'])} roads, "
              f"{len(layout['stands'])} stands, {len(layout['rocks'])} rocks, sea {layout['sea_level']}")
        return {"terrain": terrain, "wild_layout": layout}


def contract_issues(layout, terrain=None):
    """What in a served (terrain, wild_layout) breaks THE SPIKE CONTRACT's shape: [] when it holds. The probe
    and anyone who changes this module stand on it."""
    from db import open_country as oc
    bad = []

    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    def pt(p):
        return isinstance(p, (list, tuple)) and len(p) == 2 and all(num(v) for v in p)

    def pts(ps, n=2):
        return isinstance(ps, list) and len(ps) >= n and all(pt(p) for p in ps)

    if terrain is not None:
        if not isinstance(terrain, dict) or terrain.get("side") != SIDE or terrain.get("cell") != CELL \
                or not pt(terrain.get("origin")) or not str(terrain.get("url", "")).startswith("/api/world/terrain/wild/"):
            bad.append(f"terrain {terrain}")
    for k in ("version", "biome", "kind", "center", "heart", "sea_level", "roads", "paths", "water", "cliff",
              "stands", "rocks", "landmark", "site", "silhouettes", "cover"):
        if k not in layout:
            bad.append(f"missing {k}")
    if bad:
        return bad
    if layout["version"] != VERSION or not pt(layout["center"]) or not num(layout["heart"]):
        bad.append("version/center/heart")
    biome = layout.get("biome")
    if "snow_line" in layout:
        sl_ = layout["snow_line"]
        if sl_ is not None and not num(sl_):
            bad.append(f"snow_line {sl_}")
        elif biome in ("Mountainside", "Highland Pass") and not num(sl_):
            bad.append(f"snow_line {sl_} for {biome}")
        elif biome not in ("Mountainside", "Highland Pass") and sl_ is not None:
            bad.append(f"snow_line {sl_} for {biome}")
    if "form" in layout:
        allowed_forms = FORMS.get(biome)
        if biome == "Cliffs" and layout.get("kind") in LOW_COAST_KINDS:
            allowed_forms = ("bay", "salt_marsh")
        if allowed_forms is None:
            if layout["form"] is not None:
                bad.append(f"form {layout['form']} for {biome}")
        elif layout["form"] not in allowed_forms:
            bad.append(f"form {layout['form']} not in {allowed_forms}")
    if "lake_shore" in layout:
        has_lake = any(isinstance(w, dict) and w.get("kind") == "lake" for w in layout.get("water", []))
        if has_lake:
            if layout["lake_shore"] not in ("reed", "stony"):
                bad.append(f"lake_shore {layout['lake_shore']}")
        elif layout["lake_shore"] is not None:
            bad.append(f"lake_shore {layout['lake_shore']} without lake")
    if terrain and pt(layout["center"]) and pt(terrain["origin"]):
        if any(abs(terrain["origin"][i] - (layout["center"][i] - HALF_MAP)) > 1e-3 for i in (0, 1)):
            bad.append("origin is not center - 300")
    if layout["sea_level"] is not None and not num(layout["sea_level"]):
        bad.append("sea_level")
    for r in layout["roads"]:
        if r.get("cls") not in ROAD_W or not num(r.get("w")) or not pts(r.get("pts")):
            bad.append(f"road {str(r)[:80]}")
    for p in layout["paths"]:
        if not num(p.get("w")) or not pts(p.get("pts")):
            bad.append(f"path {str(p)[:80]}")
    for w in layout["water"]:
        if w.get("kind") not in ("sea", "river", "lake", "fen") or not num(w.get("level")):
            bad.append(f"water {str(w)[:80]}")
        elif w["kind"] == "river":
            if not pts(w.get("line")) or not num(w.get("width")) or not pt(w.get("flow")):
                bad.append("river shape")
            elif "islands" in w and (not isinstance(w["islands"], list) or not all(pts(q, 3) for q in w["islands"])):
                bad.append("river islands")
        elif not pts(w.get("poly"), 3):
            bad.append(f"{w['kind']} poly")
    if layout["cliff"] is not None and not pts(layout["cliff"]):
        bad.append("cliff")
    species = {"oak", "lime", "birch", "pine", "spruce", "fir", "bush", "dead"}
    for s in layout["stands"]:
        if s.get("species") not in species or not all(num(s.get(k)) for k in ("x", "z", "r", "density")):
            bad.append(f"stand {s}")
            break
    for r in layout["rocks"]:
        if not all(num(r.get(k)) for k in ("x", "z", "r", "h")):
            bad.append(f"rock {r}")
            break
        if "kind" in r and r.get("kind") not in ROCK_KINDS:
            bad.append(f"rock kind {r.get('kind')}")
            break
        if r.get("kind") == "spoil" and not (6.0 <= float(r["r"]) <= 14.0 and 2.0 <= float(r["h"]) <= 5.0):
            bad.append(f"spoil rock {r}")
            break
    if "ferry_rope" in layout and layout["ferry_rope"] is not None:
        fr_ = layout["ferry_rope"]
        if not (isinstance(fr_, (list, tuple)) and len(fr_) == 2 and all(pt(q) for q in fr_)):
            bad.append(f"ferry_rope {fr_}")
    lm = layout["landmark"]
    if lm is not None:
        if not (isinstance(lm.get("kind"), str) and num(lm.get("yaw")) and pt(lm.get("door"))
                and pts(lm.get("footprint"), 3) and lm.get("pad_y") == 0
                and lm.get("material") in ("timber", "stone", "rubble") and isinstance(lm.get("massing"), list)):
            bad.append("landmark")
        if lm.get("kind") == "Ferry Crossing" and "ferry_rope" in layout:
            fr_ = layout.get("ferry_rope")
            if not (isinstance(fr_, (list, tuple)) and len(fr_) == 2 and all(pt(q) for q in fr_)):
                bad.append("missing/bad ferry_rope on Ferry Crossing")
        for b in lm.get("massing") or []:
            if not isinstance(b, dict):
                bad.append(f"massing {b}")
                continue
            shp = b.get("shape")
            if shp not in ("box", "tower", "lean_to", "jetty", "slip", "raft", "cave_mouth", "headframe", "adit",
                           "clamp", "palisade", "sails", "wheel"):
                bad.append(f"massing shape {b}")
                continue
            if "stilts_h" in b and b["stilts_h"] is not None:
                if shp != "box" or not num(b["stilts_h"]) or not (1.2 <= float(b["stilts_h"]) <= 2.0):
                    bad.append(f"stilts_h {b}")
            if "material_upper" in b and b["material_upper"] is not None:
                if shp != "box" or b["material_upper"] not in ("timber", "stone", "rubble"):
                    bad.append(f"material_upper {b}")
            if "roof_pitch" in b and b["roof_pitch"] is not None:
                if shp != "box" or not num(b["roof_pitch"]) or not (30.0 <= float(b["roof_pitch"]) <= 65.0):
                    bad.append(f"roof_pitch {b}")
            if "parapet" in b and b["parapet"] is not None:
                if shp != "tower" or not num(b["parapet"]) or not (0.5 <= float(b["parapet"]) <= 2.0):
                    bad.append(f"parapet {b}")
            if "material" in b and b["material"] is not None:
                if b["material"] not in ("timber", "stone", "rubble"):
                    bad.append(f"block material {b}")
            if shp in ("box", "tower", "lean_to"):
                if b.get("roof") not in ("thatch", "slate", "turf", "none", "gallery") or not all(
                        num(b.get(k)) for k in ("x", "z", "w", "d", "h")):
                    bad.append(f"massing {b}")
                if shp == "tower" and (not all(num(b.get(k)) for k in ("r_base", "r_top"))
                                       or float(b["r_base"]) <= 0.0 or float(b["r_top"]) <= 0.0):
                    bad.append("tower radii")
            elif shp == "jetty":
                if not all(num(b.get(k)) for k in ("x", "z", "w", "d", "yaw", "deck_y", "pile_step")) or not (
                        2.0 <= float(b["w"]) <= 3.0 and 8.0 <= float(b["d"]) <= 14.0
                        and 0.3 <= float(b["deck_y"]) <= 0.9 and 0.5 <= float(b["pile_step"]) <= 5.0):
                    bad.append(f"jetty {b}")
            elif shp == "slip":
                if not all(num(b.get(k)) for k in ("x", "z", "w", "d", "yaw", "deck_y", "pile_step")) or not (
                        2.0 <= float(b["w"]) <= 3.0 and 8.0 <= float(b["d"]) <= 14.0
                        and abs(float(b["deck_y"])) < 1e-6 and 0.5 <= float(b["pile_step"]) <= 5.0):
                    bad.append(f"slip {b}")
            elif shp == "raft":
                if not all(num(b.get(k)) for k in ("x", "z", "w", "d", "yaw", "deck_y")) or not (
                        3.0 <= float(b["w"]) <= 4.0 and 5.0 <= float(b["d"]) <= 7.0
                        and abs(float(b["deck_y"]) - 0.2) < 0.05):
                    bad.append(f"raft {b}")
            elif shp == "cave_mouth":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "w", "h", "depth")) or not (
                        4.0 <= float(b["w"]) <= 7.0 and 3.0 <= float(b["h"]) <= 5.0
                        and 6.0 <= float(b["depth"]) <= 10.0):
                    bad.append(f"cave_mouth {b}")
            elif shp == "headframe":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "w", "h")) or not (
                        3.5 <= float(b["w"]) <= 5.0 and 8.0 <= float(b["h"]) <= 12.0):
                    bad.append(f"headframe {b}")
            elif shp == "adit":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "w", "h", "depth")) or not (
                        2.5 <= float(b["w"]) <= 3.5 and 2.5 <= float(b["h"]) <= 3.2
                        and 6.0 <= float(b["depth"]) <= 10.0):
                    bad.append(f"adit {b}")
            elif shp == "clamp":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "r", "h")) or not (
                        2.5 <= float(b["r"]) <= 4.0
                        and (1.6 <= float(b["h"]) <= 2.4 or abs(float(b["h"]) - 0.3) < 0.05)):
                    bad.append(f"clamp {b}")
            elif shp == "palisade":
                ring_p = b.get("ring")
                gate_p = b.get("gate")
                if (not all(num(b.get(k)) for k in ("x", "z", "w", "d", "h", "yaw"))
                        or not (1.2 <= float(b["h"]) <= 3.0)
                        or b.get("material") not in ("timber", "stone")
                        or not pts(ring_p, 4)
                        or math.hypot(float(ring_p[0][0]) - float(ring_p[-1][0]),
                                      float(ring_p[0][1]) - float(ring_p[-1][1])) > 1e-2
                        or not pt(gate_p)):
                    bad.append(f"palisade {b}")
                else:
                    from shapely.geometry import LineString, Point as SPoint
                    if LineString([(float(q[0]), float(q[1])) for q in ring_p]).distance(
                            SPoint(float(gate_p[0]), float(gate_p[1]))) > 1.0:
                        bad.append(f"palisade gate off ring {b}")
            elif shp == "sails":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "r", "hub_h")) or not (
                        0.0 <= float(b["yaw"]) <= 360.0 and 6.0 <= float(b["r"]) <= 9.0
                        and 5.0 <= float(b["hub_h"]) <= 12.0):
                    bad.append(f"sails {b}")
            elif shp == "wheel":
                if not all(num(b.get(k)) for k in ("x", "z", "yaw", "r", "w")) or not (
                        0.0 <= float(b["yaw"]) <= 360.0 and 2.0 <= float(b["r"]) <= 3.0
                        and 0.8 <= float(b["w"]) <= 1.2):
                    bad.append(f"wheel {b}")
    site = layout["site"]
    want_site = _site_of(layout.get("kind")) if lm is None else None
    if want_site is None:
        if site is not None:
            bad.append(f"site {site}")
    else:
        if not (isinstance(site, dict) and site.get("kind") == want_site["kind"]
                and num(site.get("pad_r")) and site["pad_r"] > 0
                and num(site.get("clear_r"))
                and abs(site["pad_r"] - want_site["pad_r"]) < 1e-3
                and abs(site["clear_r"] - (site["pad_r"] + 6.0)) < 1e-3):
            bad.append(f"site {site}")
        else:
            if any(k not in ("kind", "pad_r", "clear_r", "face", "cave", "peak", "barrow", "knoll", "footprint", "mounds", "stumps") for k in site):
                bad.append(f"site keys {site}")
            if "face" in site:
                fc = site["face"]
                if not (isinstance(fc, dict) and site.get("kind") == "Quarry"
                        and num(fc.get("bearing")) and 0.0 <= float(fc["bearing"]) <= 360.0
                        and num(fc.get("w")) and 25.0 <= float(fc["w"]) <= 45.0
                        and isinstance(fc.get("tiers"), int) and not isinstance(fc.get("tiers"), bool)
                        and 2 <= fc["tiers"] <= 4
                        and num(fc.get("tier_h")) and 3.0 <= float(fc["tier_h"]) <= 5.0
                        and num(fc.get("tier_d")) and 4.0 <= float(fc["tier_d"]) <= 8.0):
                    bad.append(f"site.face {fc}")
            if "cave" in site:
                cv = site["cave"]
                if not (isinstance(cv, dict) and site.get("kind") == "Cave Entrance"
                        and all(num(cv.get(k)) for k in ("x", "z", "yaw", "w", "h", "depth"))
                        and 0.0 <= float(cv["yaw"]) <= 360.0
                        and 4.0 <= float(cv["w"]) <= 7.0
                        and 3.0 <= float(cv["h"]) <= 5.0
                        and 6.0 <= float(cv["depth"]) <= 10.0):
                    bad.append(f"site.cave {cv}")
            if "peak" in site:
                pk = site["peak"]
                if not (isinstance(pk, dict) and site.get("kind") == "Griffon's Peak"
                        and all(num(pk.get(k)) for k in ("x", "z", "h", "eyrie_r"))
                        and 10.0 <= float(pk["h"]) <= 18.0
                        and 2.0 <= float(pk["eyrie_r"]) <= 3.5):
                    bad.append(f"site.peak {pk}")
            if pt(layout["center"]):
                cx, cz = layout["center"]
                if any(math.hypot(s["x"] - cx, s["z"] - cz) <= site["clear_r"] for s in layout["stands"]
                       if num(s.get("x")) and num(s.get("z"))):
                    bad.append("stand in site clear_r")
                if any(math.hypot(r["x"] - cx, r["z"] - cz) <= (
                        site["clear_r"] if r.get("kind") in ("stack", "shelf") else site["pad_r"])
                       for r in layout["rocks"]
                       if num(r.get("x")) and num(r.get("z"))):
                    bad.append("rock in site pad_r/clear_r")
                if any(math.hypot(q[0] - cx, q[1] - cz) < site["clear_r"] - 1e-3
                       for r in layout["roads"] for q in r.get("pts", []) if pt(q)):
                    bad.append("road in site clear_r")
                if any(math.hypot(q[0] - cx, q[1] - cz) < site["clear_r"] - 1e-3
                       for p in layout["paths"] for q in p.get("pts", []) if pt(q)):
                    bad.append("path in site clear_r")
                sk = site.get("kind")
                s3_owner = {
                    "barrow": "Burial Mound",
                    "knoll": "Watchtower Ruin",
                    "footprint": "Overgrown Ruins",
                    "mounds": "Ancient Battlefield",
                    "stumps": "Logging Camp",
                }
                for s3_k, want_sk in s3_owner.items():
                    if s3_k in site and sk != want_sk:
                        bad.append(f"site {s3_k} on {sk}")
                if "barrow" in site:
                    br = site["barrow"]
                    if not (isinstance(br, dict)
                            and all(num(br.get(k)) for k in ("x", "z", "len", "w", "h", "yaw"))
                            and 14.0 <= float(br["len"]) <= 24.0
                            and 6.0 <= float(br["w"]) <= float(br["len"])
                            and 2.5 <= float(br["h"]) <= 4.5):
                        bad.append(f"site barrow {br}")
                if "knoll" in site:
                    kn = site["knoll"]
                    if not (isinstance(kn, dict)
                            and all(num(kn.get(k)) for k in ("x", "z", "r", "h"))
                            and 4.0 <= float(kn["r"]) <= float(site["pad_r"])
                            and 3.0 <= float(kn["h"]) <= 6.0):
                        bad.append(f"site knoll {kn}")
                if "footprint" in site:
                    fp_s = site["footprint"]
                    if not (isinstance(fp_s, list) and 1 <= len(fp_s) <= 2 and all(pts(ring, 4) for ring in fp_s)):
                        bad.append(f"site footprint {fp_s}")
                    else:
                        xs_fp = [float(p[0]) for ring in fp_s for p in ring]
                        zs_fp = [float(p[1]) for ring in fp_s for p in ring]
                        span_fp = max(max(xs_fp) - min(xs_fp), max(zs_fp) - min(zs_fp))
                        if not (12.0 <= span_fp <= 24.0):
                            bad.append(f"site footprint span {span_fp}")
                if "mounds" in site:
                    ms = site["mounds"]
                    if not (isinstance(ms, list) and 2 <= len(ms) <= 4
                            and all(isinstance(m, dict) and all(num(m.get(k)) for k in ("x", "z", "r", "h"))
                                    and 1.0 <= float(m["r"]) <= 6.0 and 0.6 <= float(m["h"]) <= 1.2
                                    for m in ms)):
                        bad.append(f"site mounds {ms}")
                if "stumps" in site:
                    st = site["stumps"]
                    if not (isinstance(st, list) and 15 <= len(st) <= 30
                            and all(isinstance(s_, dict) and all(num(s_.get(k)) for k in ("x", "z", "r"))
                                    and 0.25 <= float(s_["r"]) <= 0.5
                                    for s_ in st)):
                        bad.append(f"site stumps {str(st)[:80]}")
                    else:
                        for s_ in st:
                            sd = math.hypot(float(s_["x"]) - cx, float(s_["z"]) - cz)
                            sr = float(s_["r"])
                            if sd - sr < float(site["pad_r"]) - 1e-3 or sd + sr > 27.5 + 1e-3:
                                bad.append(f"stump out of bounds {s_}")
                                break
                            if any(math.hypot(float(s_["x"]) - q[0], float(s_["z"]) - q[1])
                                   < float(r.get("w", 0.0)) * 0.5 + sr
                                   for r in layout["roads"] for q in r.get("pts", []) if pt(q)):
                                bad.append(f"stump on road {s_}")
                                break
    for s in layout["silhouettes"]:
        if s.get("kind") not in ("castle", "village", "town", "mountains") or not all(
                num(s.get(k)) for k in ("bearing_deg", "dist_m")):
            bad.append(f"silhouette {s}")
    if set(layout["cover"]) != {"grass", "bracken", "heather", "marram", "reed"} or not all(
            0.0 <= float(v) <= 1.0 for v in layout["cover"].values()):
        bad.append("cover")
    return bad


validate_layout = contract_issues


def load_heights(host_id):
    """The cached heightmap as a [600, 600] float32 array, or None."""
    bp = heightmap_path(host_id)
    if not os.path.exists(bp):
        return None
    return np.fromfile(bp, dtype="<f4").reshape(SIDE, SIDE)


def water_reach(conn, structure_id, hidden=None):
    """Metres from a wild host's centre to its water's edge along the water bearing (the cliff top, the
    waterline, the river's bank), or None (no water, or a fen's scattered pools). open_country stands the
    dressing that wants the water's side (a boat, a wreck) just inside it. Facts only: no heightmap."""
    from db import open_country as oc
    try:
        f = facts(conn, structure_id, room={"id": None, "x": oc.CENTRE, "y": oc.CENTRE, "half": oc.HALF},
                  hidden=hidden)
    except LookupError:
        return None
    if f["coast"]:
        return f["coast"]["dist"]
    if f["river"]:
        return max(4.0, f["river"]["dist"] - f["river"]["width"] / 2.0)
    if f.get("beck"):
        return max(4.0, f["beck"]["dist"] - f["beck"]["width"] / 2.0)
    return None


# ---------------------------------------------------------------------------
# THE SPIKE PLACES (the look bench stages these): a Cliffs point's Lighthouse, a Forest point's Hunter's Cabin,
# a Hills point's Shepherd's Hut, the four built water landmarks (Ferry Crossing, Fishing Shack, Swamp Witch's
# Hut, Smuggler's Cove), the S2 high-ground built landmarks (Mine Shaft, Alpine Cabin), the S3b lowland built
# landmarks (Charcoal Burner's Kiln, Ranger's Outpost, Bandit Hideout), the four branch kinds (Windmill,
# Watermill, Isolated Monastery, Farmstead), or any scene-mode landmark kind in open_country.KINDS.
# ---------------------------------------------------------------------------
SPIKE = {
    "Lighthouse": "Cliffs",
    "Hunter's Cabin": "Forest",
    "Shepherd's Hut": "Hills",
    "Ferry Crossing": "Riverbank",
    "Fishing Shack": "Coastline",
    "Swamp Witch's Hut": "Wetlands",
    "Smuggler's Cove": "Cliffs",
    "Mine Shaft": "Mountainside",
    "Alpine Cabin": "Mountainside",
    "Charcoal Burner's Kiln": "Forest",
    "Iron Bog": "Wetlands",
    "Vineyard": "Hills",
    "Ranger's Outpost": "Forest",
    "Bandit Hideout": "Scrubland",
    "Windmill": "Plains",
    "Watermill": "Riverbank",
    "Isolated Monastery": "Hills",
    "Farmstead": "Plains",
}


def stage_spike_place(conn, kind):
    """The host id of a staged spike place of `kind` (a key of SPIKE, or a 'scene'/'branch'-mode kind in
    open_country.KINDS), its interior, wild room and map made. Idempotent: a second call finds the same host."""
    import uuid
    from db import open_country as oc
    from db import poi_generator as pg
    mode = oc.mode_of(kind)
    is_scene = mode == "scene"
    is_branch = mode == "branch"
    biomes = []
    if kind in SPIKE:
        biomes.append(SPIKE[kind])
    for b, lst in pg.BIOME_LOCATIONS.items():
        if any(k == kind for k, _w in lst) and b not in biomes:
            biomes.append(b)
    if not biomes:
        raise KeyError(kind)
    host = None
    biome = biomes[0]
    by_biome = {}
    for b_cand in biomes:
        pts = _rows(conn, "MATCH (p:LocationNode) WHERE p.type = $t RETURN p.id, p.name, p.x, p.y, p.elevation, "
                          "p.blob ORDER BY p.id", {"t": b_cand})
        r_pts = {r[0] for r in _rows(conn, "MATCH (p:LocationNode)-[:HAS_ROAD]->(q:LocationNode) WHERE p.type = $t "
                                           "RETURN DISTINCT p.id", {"t": b_cand})}
        by_biome[b_cand] = (pts, r_pts)
        if is_scene or is_branch:
            for pid, _n, _x, _y, _e, _b in pts:
                if pid not in r_pts:
                    continue
                for sid, sname, sblob in _rows(
                        conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                              "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id", {"p": pid}):
                    sb = oc._blob(sblob)
                    if sb.get("point_scene") or sb.get("estate_of"):
                        continue
                    if oc.kind_of(sb, sname) == kind:
                        host = sid
                        biome = b_cand
                        break
                if host is not None:
                    break
        else:
            for pid, _n, _x, _y, _e, _b in pts:
                for sid, sname, sblob in _rows(
                        conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                              "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id", {"p": pid}):
                    sb = oc._blob(sblob)
                    if sb.get("spike") and oc.kind_of(sb, sname) == kind:
                        host = sid
                        biome = b_cand
                        break
                if host is not None:
                    break
                h = oc.landmark_host_of_point(conn, pid)
                hit = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob, s.x, s.y", {"id": h}) if h else None
                if hit is not None and oc.kind_of(oc._blob(hit[1]), hit[0]) == kind:
                    if kind in WATER_DOOR_KINDS:
                        hb = oc._blob(hit[1])
                        has_rm = _one(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                                            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"id": h}) is not None
                        if has_rm and not hb.get("spike"):
                            want_wb = _water_bearing_for_struct(conn, h, hit[0], hb, float(hit[2] or 0.0), float(hit[3] or 0.0))
                            cur_ang = hb.get("angle")
                            if cur_ang is None or (want_wb is not None and abs((float(cur_ang) - want_wb + 180.0) % 360.0 - 180.0) > 1.0):
                                continue
                    host = h
                    biome = b_cand
                    break
        if host is not None:
            break
    if host is None:
        pick = None
        for b_cand in biomes:
            pts, r_pts = by_biome[b_cand]
            cand = next((p for p in pts if p[0] in r_pts
                         and not oc._blob(p[5]).get("estate_of")
                         and oc.landmark_host_of_point(conn, p[0]) is None), None)
            if cand is not None:
                pick, biome = cand, b_cand
                break
        if pick is None:
            for b_cand in biomes:
                pts, r_pts = by_biome[b_cand]
                cand = next((p for p in pts if p[0] in r_pts
                             and not oc._blob(p[5]).get("estate_of")), None)
                if cand is not None:
                    pick, biome = cand, b_cand
                    break
        if pick is None:
            raise LookupError(f"no {biomes[0]} point with a road to stand a {kind} by")
        pid, pname, px, py, pelev, praw = pick
        sid = "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign-spike|{pid}|{kind}"))
        if _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": sid}) is None:
            meta = oc.scene_meta(biome, pid, oc._blob(praw), kind)
            brg = meta.get("water_bearing")
            if brg is None:
                brg = _unit(f"{sid}|spike") * 360.0
            dx, dz = _dir(brg)
            blob = {"kind": kind, "charter_subcategory": kind, "spike": True}
            conn.execute("BEGIN TRANSACTION")
            try:
                conn.execute(
                    "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', x: $x, y: $y, elevation: $e, "
                    "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
                    "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                    {"id": sid, "n": kind, "x": float(px) if (is_scene or is_branch) else float(px) + 1.2 * dx,
                     "y": float(py) if (is_scene or is_branch) else float(py) + 1.2 * dz,
                     "e": float(pelev or 0.0), "b": json.dumps(blob)})
                conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
                             {"p": pid, "s": sid})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            print(f"[wild_map] staged a {kind} ({sid}) beside {pname} ({pid})")
        host = sid
    if is_scene:
        oc.mint_scene_room(conn, host)
    else:
        # a branch kind hosts its place as a built one does (bug inbox 10-21 eve): its
        # poi_generator interior, and the wild room before its own front door
        oc.ensure_landmark_host(conn, host)
    try:
        ensure_map(conn, host)
    except Exception as exc:
        print(f"[wild_map] staged {host} but its map failed: {exc}")
    return host



