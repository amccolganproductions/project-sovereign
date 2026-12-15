"""The settlement SETTING record (settlement-setting epic, phase 1, 2026-10-04).

Every Settlement and Village blob of a NEW world carries `setting`: where the
place really stands, read off the same geometry the maps draw -- the exported
heightfield (assets/heightmap.bin, `export_terrain_data`'s array), the river and
road polylines, the Mountain polygons and the Forest/Wetlands points. The user's
tier-2 to tier-3 link reads it to know which side the sea, the river and the
roads are on, how the ground lies and where the woods stand.

Old worlds have no `setting`; every reader must tolerate its absence.

SCHEMA (v 1). Bearings are COMPASS degrees from the place: 0 = map north (the
top of the world map, -y; tier 3's -z), 90 = east (+x), clockwise. Distances are
world map units (1 unit = 1 heightfield pixel). Tier 3 maps a world offset
(dx, dy) to local (dx, dz) / 0.015 about the layout's centre.

  v            1
  map_radius   the tier-3 map's half-width in map units (layout size * 0.015 / 2:
               village ~4-6, town ~5-7.5, city ~9-13.5)
  coast        {dist, bearing_deg, kind: 'beach'|'cliff'|'shore', lake: bool}
               or None. The nearest water of the heightfield (height <= 0: sea,
               lake or a gap between polygons; `lake` when that water body is a
               Lake node's). None beyond COAST_RECORD. dist 0 = in the water.
  river        {dist, through: bool, crossings: [{bearing_deg}],
               flow_bearing_deg, width} or None (none within RIVER_RECORD).
               `through`: a river enters the map disc (dist < map_radius);
               `crossings`: where each river within the disc meets its rim;
               flow = the nearest river's downstream direction there (paths run
               source to mouth); width = 2 x the atlas's half-width
               (valleys.ts RIVER_HW: 0.3 at a source to 1.5 at full flow, flow
               approximated by the river length upstream of that point).
  roads        [{bearing_deg, class: 'kings'|'local'|'pass'|'border', to_id}]
               -- every road where it meets the map disc's rim, sorted by
               bearing; `to_id` is the road's endpoint on that side.
               class: the client's roadClass (routes.ts) -- 'pass' if an end is
               a Mountain or Highland Pass, 'kings' if cost 1 between
               Fortifications of different counties -- plus 'border' for any
               other road whose ends lie in different counties.
  kings_road   'through' (>= 2 King's Road crossings of the rim), 'ends' (1: the
               road ends inside the map, at its castle) or None. DERIVED from the
               real roads, never rolled.
  relief       {elevation, relief8, slope, aspect_deg, hilltop}: the heightfield
               height at the place (x30 export units), max-min of the land within
               8 units, the gradient magnitude (height per unit), the compass
               bearing the ground FALLS toward (None when flat), and whether the
               place crowns a local rise.
  on_hills     relief8 >= HILLS_REL8 -- tier 3's elevation_type 'hills'.
  woods        {density, by_octant: [8 floats, N NE E SE S SW W NW]}: an
               analytical forest cover 0..1 in and around the map disc (see
               `Woods`).
  open         low woods and low relief (the honest `has_plains`).
  mountains    {dist, bearing_deg} to the nearest Mountain polygon, or None
               beyond MOUNTAIN_RECORD.

SCHEMA v 2 (town-layout epic B2, 2026-11-13; logs/townlay/PLAN_B.md "AFTER ARGON revB" #3):
a NEW world's towns and villages carry it (the forge passes v2=True); every v 1 key above
keeps its meaning, so a reader written for v 1 reads a v 2 record unchanged, and nothing may
REQUIRE a v 2 key (an old world's places keep their v 1 record, or none, for good). Added:

  roads[]      + to_type: the LocationNode type of `to_id`;
               + is_seat_fort: the road's far end is the castle of this place's own county
                 and the place is the county seat (blob.seat);
               + a road whose far END lies INSIDE the map disc (a city's own castle stands
                 within its map, so no rim crossing ever named it) yields a record at the
                 direct bearing of that end with `inside: true` and `dist`. kings_road is
                 still counted from the rim crossings alone.
  river        + bearing_deg: when not `through`, the compass bearing to the nearest point
                 of the nearest river (None when through);
               + width_m: the water's width in METRES for the town plan (`width` stays the
                 atlas's world-unit ribbon, 0.6..3.0: used raw it would be a lake);
               + crossings ordered UPSTREAM -> DOWNSTREAM: those of the nearest river
                 (`main: true`, `along`: map units along it from the place, negative
                 upstream) by `along`, then any other river's (`main: false`) by bearing.
  seat         the blob's seat flag (a county seat town), for the plan (set by the forge).
  castle       (town-layout P4a) a seat town whose castle is `joined` or `citadel`
               (blob.seat_form, place_siting): {form, fort_id, bearing_deg, dist, grounds_m,
               tier} -- the TRUE compass bearing and distance (map units) from the
               town to the fort node's own position (never a road's rim crossing), the
               reservation the town keeps for the castle grounds (castle_reserve_m, by the
               tier) and the fort's tier as castle_tier reads it, pure from the forge's
               facts (castle_setting); absent for a separate castle and every old record.

The wilderness points' scene setting (open_country.forge_setting) stays v 1.

The legacy booleans every reader already keeps reading are DERIVED from it
(`legacy_flags`): has_sea = a coast within HAS_SEA_DIST (sea or lake);
has_river = through, or within HAS_RIVER_DIST; has_mountain = a Mountain
polygon within HAS_MOUNTAIN_DIST ("near mountains", the quarry sense -- towns
stand on hills, never on a mountain); has_forest = woods.density >=
FOREST_DENSITY; has_plains = open.

PURE: numpy, scipy.ndimage, shapely and arithmetic. Nothing here draws from
`random` or `np.random`.
"""
import math

import numpy as np

# --------------------------------------------------------------------------
# Thresholds
# --------------------------------------------------------------------------
SCHEMA_VERSION = 1
SCHEMA_VERSION_V2 = 2
# A road end nearer the place than this (map units) is the place itself, not a far end inside
# its map (v 2's inside-the-disc records).
INSIDE_MIN = 0.5
# The town plan's river width in metres from the atlas width w (world units): a + b * (w - c),
# clamped to RIVER_W_M_CLAMP -- the SAME formula as town_plan.RIVER_W_M, which keeps it only
# as the fallback for a v 1 record.
RIVER_W_M = (7.0, 12.0, 0.6)
RIVER_W_M_CLAMP = (6.0, 60.0)
# (PLAN_CT2 R8, the user 11-18: "are rivers always so skinny?") RIVER RULE 2: a river record forged with the
# marker (`rule`: 2, stamped by river_setting while RIVER_RULE >= 2) is as wide as its importance - a convex
# curve over the atlas width w: metres = a + b * ((w - w0) / span) ** p, clamped to RIVER_W2_CLAMP, so a source
# stays small and a major river through a big town runs wide: w 0.6 -> 10 m, 1.0 -> 15, 1.5 -> 31, 2.2 -> 65,
# 3.0 -> 120. A record without the marker (every older world's) keeps RIVER_W_M exactly.
RIVER_RULE = 2
# (PLAN_RIVERS_I) RIVER COURSE RULE: how the forge lays a river into the land. 1 = the old way (every world before
# Rivers I: the 85% blurred trench in export_terrain, undone again by the client's uncarve). 2 = no trench (R0), and
# from I-b/I-c the never-uphill routing and winding courses. Threaded explicitly (MapGenerator, export_terrain_data,
# POIGenerator, build_world), stamped on GameState.river_course_rule at birth; world_river_course_rule reads it.
# Flipped to 2 on 2026-11-20 with Rivers I (the user approved its review and wants to play it; Rivers II waits for
# the landforms epic). Existing worlds keep their stamped rule.
RIVER_COURSE_RULE = 2
RIVER_W2 = (10.0, 110.0, 0.6, 2.4, 1.7)    # a, b, w0, span, p
RIVER_W2_CLAMP = (10.0, 120.0)
# (PLAN_CT2 X1) CROSSING RULE 2: what a road builds at a river follows db/crossings.crossing_kind (ford / timber /
# stone / ferry by the width, the road and the place). Stamped at forge as `crossing_rule` in each place's v 2
# setting (network_setting); a setting without it (every older world's) keeps the old crossings exactly.
CROSSING_RULE = 2
# The hills line: relief within 8 units at the place's own spot. A CALIBRATED
# CONSTANT, not a per-world percentile: the 75th percentile of relief8 over the
# 988 settlements of the four audited worlds (10-04 terrain audit:
# p50 1.40, p75 2.76, p90 4.40; per world 2.1-3.5). The world's interior land
# runs much higher (p75 5.9-8.3) -- that is the mountains, where no town stands.
HILLS_REL8 = 2.8
HAS_SEA_DIST = 6.0
HAS_RIVER_DIST = 5.0
HAS_MOUNTAIN_DIST = 25.0
FOREST_DENSITY = 0.30
OPEN_WOODS = 0.15
COAST_RECORD = 25.0
RIVER_RECORD = 25.0
MOUNTAIN_RECORD = 60.0
# A hilltop: within this of the highest land 4 units round, and this far above
# the ring 8 units out.
HILLTOP_TOL = 0.15
HILLTOP_RISE = 1.0
# The coast's kind, read 3 units inland from the water: high ground = cliff,
# low = beach. A Cliffs / Beach wilderness point near the shore wins.
COAST_KIND_INLAND = 3.0
CLIFF_H = 6.0
BEACH_H = 3.0
COAST_POINT_NEAR = 10.0
# Woods: the client landcover's point covers (landcover.ts WILD table).
WOODS_POINTS = {"Forest": (23.0, 0.96), "Wetlands": (15.0, 0.46)}
# The scope markers a new world's castle and fort settings carry (castle_setting's `fit_rule`, fort_setting's
# `crown_rule`). 2 since 11-24 (PLAN_CT CT-12, user: "switch it on"): a NEW world's joined/citadel seats are drawn
# INSIDE their town (castle_fit / town_castle) and every fort is sited on ground it can level; with ESTATE_RULE = 2
# for lone forts, every seat is now an estate or in its town - before this, joined seats fell back to the bare square
# (11-24 Kingsmere). An old world keeps what it was forged with (the markers are stamped at forge).
CASTLE_FIT_RULE = 2
CROWN_RULE = 2
# (PLAN_ESTATES §2) a LONE fort's scope marker: at 2 it is forged as an ESTATE (a village-sized ground the castle is
# sited on, db/estate.py). 2 since 11-20 (user approved the estates review): a NEW world's lone forts are estates; an
# old world keeps its forts as forged (fort_setting stamps only at forge). CASTLE_FIT_RULE / CROWN_RULE followed 11-24.
ESTATE_RULE = 2
ESTATE_M_BY_TIER = {1: 600, 2: 600, 3: 800, 4: 800, 5: 800}
# Rivers (valleys.ts): water half-width at a source and at full flow.
RIVER_HW = (0.3, 1.5)
FLOW_FULL = 320.0
FLAT_GRAD = 0.02

OCTANTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def bearing(x, y, tx, ty):
    """Compass bearing (0 = north = -y, 90 = east = +x) from (x, y) to (tx, ty)."""
    return math.degrees(math.atan2(tx - x, -(ty - y))) % 360.0


def _smooth01(a, b, x):
    t = np.clip((np.asarray(x, dtype=np.float64) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def bilinear_heights(h, xs, ys):
    """Bilinear samples of the grid `h` (rows = y, cols = x) at the points (vectorised);
    Terrain.heights, and export_terrain's river channel carve, read the ground through it."""
    rows, cols = h.shape
    x = np.clip(np.asarray(xs, dtype=np.float64), 0, cols - 1.001)
    y = np.clip(np.asarray(ys, dtype=np.float64), 0, rows - 1.001)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    a, b = h[y0, x0], h[y0, x0 + 1]
    c, d = h[y0 + 1, x0], h[y0 + 1, x0 + 1]
    return (a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) + c * (1 - fx) * fy + d * fx * fy).astype(np.float64)


def _r(v, nd=2):
    return None if v is None else round(float(v), nd)


# --------------------------------------------------------------------------
# The heightfield
# --------------------------------------------------------------------------
class Terrain:
    """The exported heightfield (rows = y, cols = x, map units = pixels) and
    everything derived from it once per forge: the water mask (height <= 0),
    the distance from every pixel to the nearest water pixel (and which), the
    gradient, and which water bodies are lakes."""

    def __init__(self, heightfield, lake_polys=()):
        from scipy import ndimage as ndi

        h = np.asarray(heightfield, dtype=np.float32)
        if h.ndim != 2:
            raise ValueError("heightfield must be 2-D (rows, cols)")
        self.h = h
        self._ground = {}
        self.rows, self.cols = h.shape
        self.land = h > 0.0
        water = ~self.land
        if water.any():
            d, idx = ndi.distance_transform_edt(self.land, return_indices=True)
            self.wdist = d.astype(np.float32)
            self.wr = idx[0].astype(np.int32)
            self.wc = idx[1].astype(np.int32)
        else:
            self.wdist = np.full(h.shape, np.inf, dtype=np.float32)
            self.wr = self.wc = None
        gy, gx = np.gradient(h)
        self.gx = gx.astype(np.float32)
        self.gy = gy.astype(np.float32)
        self.grad = np.hypot(self.gx, self.gy)
        # Lakes: a water body (connected water pixels) more than half inside the
        # Lake nodes' polygons.
        self.lake = None
        if lake_polys and water.any():
            from PIL import Image, ImageDraw
            img = Image.new("L", (self.cols, self.rows), 0)
            dr = ImageDraw.Draw(img)
            for poly in lake_polys:
                for ring in _rings_of(poly):
                    if len(ring) >= 3:
                        dr.polygon([(float(a), float(b)) for a, b in ring], fill=1)
            in_lake = np.array(img, dtype=bool) & water
            if in_lake.any():
                lab, _n = ndi.label(water)
                sizes = np.bincount(lab.ravel())
                hits = np.bincount(lab[in_lake], minlength=len(sizes))
                lake_ids = np.nonzero((hits * 2 >= sizes) & (np.arange(len(sizes)) > 0))[0]
                self.lake = np.isin(lab, lake_ids)

    # -- sampling ----------------------------------------------------------
    def _px(self, x, y):
        c = min(self.cols - 1, max(0, int(round(x))))
        r = min(self.rows - 1, max(0, int(round(y))))
        return r, c

    def _pxs(self, xs, ys):
        c = np.clip(np.rint(np.asarray(xs, dtype=np.float64)), 0, self.cols - 1).astype(np.int64)
        r = np.clip(np.rint(np.asarray(ys, dtype=np.float64)), 0, self.rows - 1).astype(np.int64)
        return r, c

    def heights(self, xs, ys):
        """Bilinear heights at the points (vectorised)."""
        return bilinear_heights(self.h, xs, ys)

    def height(self, x, y):
        return float(self.heights([x], [y])[0])

    def px_heights(self, xs, ys):
        """Heights at the rounded pixels (as the terrain audit samples them)."""
        r, c = self._pxs(xs, ys)
        return self.h[r, c].astype(np.float64)

    def wdists(self, xs, ys):
        """Distance to the nearest water pixel, at the rounded pixel (as the
        terrain audit measures it)."""
        r, c = self._pxs(xs, ys)
        return self.wdist[r, c].astype(np.float64)

    def grads(self, xs, ys):
        r, c = self._pxs(xs, ys)
        return self.grad[r, c].astype(np.float64)

    def is_land(self, xs, ys):
        r, c = self._pxs(xs, ys)
        return self.land[r, c]

    def water_at(self, x, y):
        """(dist, bearing or None, lake, (wx, wy)) to the nearest water pixel;
        (None, None, False, None) in a world with no water."""
        r, c = self._px(x, y)
        d = float(self.wdist[r, c])
        if not math.isfinite(d) or self.wr is None:
            return None, None, False, None
        wr, wc = int(self.wr[r, c]), int(self.wc[r, c])
        brg = None if d <= 0.0 else bearing(x, y, wc, wr)
        lake = bool(self.lake[wr, wc]) if self.lake is not None else False
        return d, brg, lake, (wc, wr)

    def _window(self, x, y, r):
        c0 = max(0, int(math.floor(x - r)))
        c1 = min(self.cols - 1, int(math.ceil(x + r)))
        r0 = max(0, int(math.floor(y - r)))
        r1 = min(self.rows - 1, int(math.ceil(y + r)))
        yy, xx = np.mgrid[r0:r1 + 1, c0:c1 + 1]
        d = np.hypot(xx - x, yy - y)
        return (slice(r0, r1 + 1), slice(c0, c1 + 1)), d

    def relief(self, x, y, rad=8.0):
        """max - min of the LAND within `rad` (the audit's rel8)."""
        sl, d = self._window(x, y, rad)
        m = (d <= rad) & self.land[sl]
        if not m.any():
            return 0.0
        v = self.h[sl][m]
        return float(v.max() - v.min())

    def land_max(self, x, y, rad):
        sl, d = self._window(x, y, rad)
        m = (d <= rad) & self.land[sl]
        return float(self.h[sl][m].max()) if m.any() else None

    def slope(self, x, y, rad=1.5):
        sl, d = self._window(x, y, rad)
        m = d <= rad
        return float(self.grad[sl][m].mean())

    def aspect(self, x, y, rad=4.0):
        """The compass bearing the ground falls toward (the mean downhill
        gradient over `rad`); None on flat ground."""
        sl, d = self._window(x, y, rad)
        m = (d <= rad) & self.land[sl]
        if not m.any():
            return None
        gx = float(self.gx[sl][m].mean())
        gy = float(self.gy[sl][m].mean())
        if math.hypot(gx, gy) < FLAT_GRAD:
            return None
        return bearing(0.0, 0.0, -gx, -gy)

    def ground(self, x, y):
        """(relief8, hilltop) at the point, cached per spot (the siting asks
        again for the same candidates)."""
        k = (round(x, 2), round(y, 2))
        got = self._ground.get(k)
        if got is None:
            h = self.height(x, y)
            rel8 = self.relief(x, y, 8.0)
            m4 = self.land_max(x, y, 4.0)
            ring = self.ring_mean(x, y, 8.0)
            hilltop = bool(m4 is not None and ring is not None and h >= m4 - HILLTOP_TOL
                           and h - ring >= HILLTOP_RISE)
            got = (rel8, hilltop)
            self._ground[k] = got
        return got

    def ring_mean(self, x, y, rad, n=16):
        a = np.arange(n) * (2.0 * math.pi / n)
        xs, ys = x + rad * np.cos(a), y + rad * np.sin(a)
        ok = self.is_land(xs, ys)
        if not ok.any():
            return None
        return float(self.heights(xs[ok], ys[ok]).mean())


def _rings_of(poly):
    """Exterior rings of a shapely polygon / multipolygon, or a stored ring list."""
    if poly is None:
        return []
    if hasattr(poly, "geom_type"):
        if poly.geom_type == "Polygon":
            return [list(poly.exterior.coords)]
        if hasattr(poly, "geoms"):
            out = []
            for g in poly.geoms:
                out.extend(_rings_of(g))
            return out
        return []
    return [poly]


def county_scale_elevation(h, county_elev, county_h):
    """A place's own elevation on the county 0..1 scale: the county's, moved by
    the place's height above or below the county's typical height
    (export_terrain lifts a county by 0.4 x 30 = 12 height units per unit of
    elevation). Clamped to 0..1."""
    if h is None or county_h is None:
        return county_elev
    return float(min(1.0, max(0.0, county_elev + (h - county_h) / 12.0)))


# --------------------------------------------------------------------------
# Water without a heightfield (a POIGenerator run with no export): the edge of
# the land polygons, less the ~1.8 units export_terrain erodes.
# --------------------------------------------------------------------------
class VectorWater:
    ERODE = 1.8

    def __init__(self, land_polys, lake_polys=()):
        from shapely.ops import unary_union
        polys = [p.buffer(0.05) for p in land_polys if p is not None]
        self.land = unary_union(polys) if polys else None
        self.edge = self.land.boundary if self.land is not None else None
        lakes = [p.buffer(0.3) for p in lake_polys if p is not None]
        self.lakes = unary_union(lakes) if lakes else None

    def water_at(self, x, y):
        from shapely.geometry import Point
        from shapely.ops import nearest_points
        if self.edge is None:
            return None, None, False, None
        p = Point(x, y)
        if not self.land.contains(p):
            return 0.0, None, bool(self.lakes is not None and self.lakes.contains(p)), (x, y)
        q = nearest_points(self.edge, p)[0]
        d = max(0.0, p.distance(q) - self.ERODE)
        lake = bool(self.lakes is not None and self.lakes.distance(q) < 0.5)
        return d, (None if d <= 0 else bearing(x, y, q.x, q.y)), lake, (q.x, q.y)


# --------------------------------------------------------------------------
# Woods: an analytical forest cover from the Forest / Wetlands points
# --------------------------------------------------------------------------
class Woods:
    """The client landcover lays forest round each Forest point (radius 23,
    weight 0.96) and marsh round each Wetlands point (radius 15); its noise and
    the background woods are not ported (fold-in 6: no landcover port). This is
    the documented PROXY: per point, w * (1 - smoothstep(0.72, 1.0, d / r)) --
    the landcover's falloff without its warp -- the strongest point winning,
    Wetlands at half weight (wet carr, not high wood), then the landcover's own
    modulation: none on steep ground (smoothstep 0.9-1.6 of the gradient), none
    above height 20-26, none within 2.5-6 of the water."""

    def __init__(self, points):
        pts = [(float(x), float(y), WOODS_POINTS[k], k) for x, y, k in points if k in WOODS_POINTS]
        self.xs = np.array([p[0] for p in pts], dtype=np.float64)
        self.ys = np.array([p[1] for p in pts], dtype=np.float64)
        self.rad = np.array([p[2][0] for p in pts], dtype=np.float64)
        self.w = np.array([p[2][1] for p in pts], dtype=np.float64)
        # the Wetlands points alone (the `wetland` flag); the density above still folds them in
        self.wet = np.array([p[3] == "Wetlands" for p in pts], dtype=bool)

    def wetland(self, x, y, reach=0.0):
        """True when a Wetlands point's own radius (WOODS_POINTS) comes within `reach` (map units) of (x, y): a
        fen or marsh on the place's own map (reach = its map radius). Pure geometry, no terrain; a dry county has
        no such point near. (Within the radius alone, 0 of 727 fixture settings were wet: no town stands IN a
        marsh, but many have one on their map.)"""
        if not self.wet.any():
            return False
        d = np.hypot(self.xs[self.wet] - float(x), self.ys[self.wet] - float(y))
        return bool((d <= self.rad[self.wet] + float(reach)).any())

    def at(self, xs, ys, terrain=None):
        xs = np.asarray(xs, dtype=np.float64)
        ys = np.asarray(ys, dtype=np.float64)
        cov = np.zeros(xs.shape, dtype=np.float64)
        if len(self.xs):
            reach = float(self.rad.max())
            near = ((self.xs > xs.min() - reach) & (self.xs < xs.max() + reach)
                    & (self.ys > ys.min() - reach) & (self.ys < ys.max() + reach))
            if near.any():
                px, py = self.xs[near], self.ys[near]
                rad, w = self.rad[near], self.w[near]
                d = np.hypot(xs[:, None] - px[None, :], ys[:, None] - py[None, :])
                v = w[None, :] * (1.0 - _smooth01(0.72, 1.0, d / rad[None, :]))
                cov = v.max(axis=1)
        if terrain is not None:
            steep = terrain.grads(xs, ys)
            hh = terrain.heights(xs, ys)
            wd = terrain.wdists(xs, ys)
            cov = cov * (1.0 - _smooth01(0.9, 1.6, steep)) * (1.0 - _smooth01(20.0, 26.0, hh)) \
                * _smooth01(2.5, 6.0, wd)
            cov = np.where(terrain.is_land(xs, ys), cov, 0.0)
        return cov

    def setting(self, x, y, rad, terrain=None):
        """{density, by_octant}: density = mean cover over the map disc (the
        centre and 16 directions at 1/3, 2/3 and the full radius); by_octant[k]
        = mean cover in the 45-degree sector k (0 = N, clockwise) at 0.5, 1.0
        and 1.5 x the radius, two directions per sector."""
        n = 16
        # compass bearing b -> offset (sin b, -cos b); sample j at j*22.5 - 11.25
        brg = (np.arange(n) * 22.5 - 11.25) % 360.0
        rb = np.radians(brg)
        dx, dy = np.sin(rb), -np.cos(rb)
        disc_r = np.array([rad / 3.0, 2.0 * rad / 3.0, rad])
        sx = np.concatenate([[x], (x + disc_r[:, None] * dx[None, :]).ravel()])
        sy = np.concatenate([[y], (y + disc_r[:, None] * dy[None, :]).ravel()])
        oct_r = np.array([0.5 * rad, rad, 1.5 * rad])
        ox = (x + oct_r[:, None] * dx[None, :]).ravel()
        oy = (y + oct_r[:, None] * dy[None, :]).ravel()
        cov = self.at(np.concatenate([sx, ox]), np.concatenate([sy, oy]), terrain)
        dens = float(cov[:len(sx)].mean())
        oc = cov[len(sx):].reshape(len(oct_r), n)
        # sample j (bearing j*22.5 - 11.25) falls in octant ((j + 1) // 2) % 8
        octs = []
        for k in range(8):
            cols = [j for j in range(n) if ((j + 1) // 2) % 8 == k]
            octs.append(round(float(oc[:, cols].mean()), 3))
        return {"density": round(dens, 3), "by_octant": octs}


# --------------------------------------------------------------------------
# Rivers
# --------------------------------------------------------------------------
class Rivers:
    """Every HAS_RIVER path (source to mouth), with the river length upstream of
    its start (the edges that flow into it, summed) for the width."""

    def __init__(self, river_edges):
        import json as _json
        from shapely.geometry import LineString
        from shapely.strtree import STRtree

        self.items = []
        for e in river_edges:
            p = e.get("path")
            if isinstance(p, str):
                try:
                    p = _json.loads(p)
                except ValueError:
                    p = None
            if not p or len(p) < 2:
                continue
            ln = LineString([(float(a), float(b)) for a, b in p])
            if ln.length <= 0:
                continue
            self.items.append({"from": e.get("from"), "to": e.get("to"), "line": ln, "acc0": 0.0})
        into = {}
        for i, it in enumerate(self.items):
            into.setdefault(it["to"], []).append(i)
        memo = {}

        def acc(i, seen):
            if i in memo:
                return memo[i]
            total = 0.0
            for j in into.get(self.items[i]["from"], []):
                if j in seen:
                    continue
                total += acc(j, seen | {j}) + self.items[j]["line"].length
            memo[i] = total
            return total

        for i in range(len(self.items)):
            self.items[i]["acc0"] = acc(i, {i})
        self.tree = STRtree([it["line"] for it in self.items]) if self.items else None

    def near(self, x, y, reach):
        from shapely.geometry import Point
        if self.tree is None:
            return []
        p = Point(x, y)
        idx = self.tree.query(p.buffer(reach))
        out = []
        for i in idx:
            it = self.items[int(i)]
            d = it["line"].distance(p)
            if d <= reach:
                out.append((d, it))
        out.sort(key=lambda t: t[0])
        return out


def _rim(x, y, rad):
    from shapely.geometry import Point
    return Point(x, y).buffer(rad, 32).exterior


def _points_of(geom):
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Point":
        return [(geom.x, geom.y)]
    if hasattr(geom, "geoms"):
        out = []
        for g in geom.geoms:
            out.extend(_points_of(g))
        return out
    if geom.geom_type in ("LineString", "LinearRing"):
        cs = list(geom.coords)
        return [cs[0], cs[-1]] if cs else []
    return []


def _crossings(line, x, y, rad, rim=None):
    """The points where `line` meets the circle of `rad` about (x, y), merged
    within 0.3 (a vertex on the rim)."""
    rim = rim if rim is not None else _rim(x, y, rad)
    pts = []
    for px, py in _points_of(line.intersection(rim)):
        if all(math.hypot(px - qx, py - qy) > 0.3 for qx, qy in pts):
            pts.append((px, py))
    return pts


def river_width_m(width, rule=1):
    """The town plan's river width in metres for an atlas width (world units); `rule` >= 2: RIVER_W2's curve."""
    if int(rule or 0) >= 2:
        a, b, w0, span, p = RIVER_W2
        t = max(0.0, float(width) - w0) / span
        return float(min(RIVER_W2_CLAMP[1], max(RIVER_W2_CLAMP[0], a + b * t ** p)))
    a, b, c = RIVER_W_M
    return float(min(RIVER_W_M_CLAMP[1], max(RIVER_W_M_CLAMP[0], a + b * (float(width) - c))))


def atlas_width(it, s):
    """A river's atlas width (world units, 2 x the half-width) `s` along one of Rivers' items."""
    f = min(1.0, (it["acc0"] + s) / FLOW_FULL)
    return 2.0 * (RIVER_HW[0] + (RIVER_HW[1] - RIVER_HW[0]) * (f ** 0.65))


def river_setting(rivers, x, y, rad, v2=False):
    """The river record. v2 (a new world's town or village): + bearing_deg (not through),
    width_m, and the crossings ordered upstream -> downstream (see the module docstring); the
    v 1 record (a wilderness point's scene, open_country) is byte-for-byte what it was."""
    from shapely.geometry import Point
    near = rivers.near(x, y, max(RIVER_RECORD, rad))
    if not near:
        return None
    d0, it0 = near[0]
    rim = _rim(x, y, rad)
    crossings = []
    for d, it in near:
        if d >= rad:
            break
        for px, py in _crossings(it["line"], x, y, rad, rim):
            crossings.append((round(bearing(x, y, px, py), 1), it is it0, px, py))
    ln = it0["line"]
    s = ln.project(Point(x, y))
    a = ln.interpolate(max(0.0, s - 0.5))
    b = ln.interpolate(min(ln.length, s + 0.5))
    flow = bearing(a.x, a.y, b.x, b.y) if (a.x, a.y) != (b.x, b.y) else None
    hw = atlas_width(it0, s) / 2.0     # (exactly the old half-width: x 2 / 2 is exact)
    rule = {"rule": int(RIVER_RULE)} if RIVER_RULE >= 2 else {}   # (R8) the marker; an older record lacks it
    if not v2:
        return {"dist": _r(d0), "through": bool(d0 < rad),
                "crossings": [{"bearing_deg": c} for c in sorted(c[0] for c in crossings)],
                "flow_bearing_deg": _r(flow, 1), "width": _r(2.0 * hw), **rule}
    # v 2: the nearest river's own crossings by their place along it (paths run source to
    # mouth, so a smaller projection is upstream), then any other river's by bearing.
    main, other = [], []
    for brg, is_main, px, py in crossings:
        if is_main:
            main.append((ln.project(Point(px, py)) - s, brg))
        else:
            other.append(brg)
    rec_c = [{"bearing_deg": brg, "main": True, "along": _r(al)} for al, brg in sorted(main)]
    rec_c += [{"bearing_deg": brg, "main": False, "along": None} for brg in sorted(other)]
    through = bool(d0 < rad)
    brg0 = None
    if not through:
        q = ln.interpolate(s)
        if (q.x, q.y) != (x, y):
            brg0 = _r(bearing(x, y, q.x, q.y), 1)
    return {"dist": _r(d0), "through": through, "crossings": rec_c,
            "flow_bearing_deg": _r(flow, 1), "width": _r(2.0 * hw),
            "bearing_deg": brg0, "width_m": _r(river_width_m(2.0 * hw, RIVER_RULE), 1), **rule}


# --------------------------------------------------------------------------
# Roads (the network setting, after every road exists)
# --------------------------------------------------------------------------
class Roads:
    """Every HAS_ROAD (one per unordered pair, its cheapest), classed as the
    client classes them (routes.ts roadClass) plus 'border'."""

    def __init__(self, road_edges, node_type, node_county):
        import json as _json
        from shapely.geometry import LineString
        from shapely.strtree import STRtree

        best = {}
        for e in road_edges:
            u, v = e.get("from"), e.get("to")
            if not u or not v or u == v:
                continue
            a, b = (u, v) if u < v else (v, u)
            try:
                cost = int(e.get("travel_cost") or 1)
            except (TypeError, ValueError):
                cost = 1
            prev = best.get((a, b))
            if prev is not None and prev[0] <= cost:
                continue
            p = e.get("path")
            if isinstance(p, str):
                try:
                    p = _json.loads(p)
                except ValueError:
                    p = None
            if not p or len(p) < 2:
                continue
            if u != a:
                p = p[::-1]
            best[(a, b)] = (cost, p)
        self.items = []
        for (a, b), (cost, p) in sorted(best.items()):
            ln = LineString([(float(q[0]), float(q[1])) for q in p])
            if ln.length <= 0:
                continue
            self.items.append({"a": a, "b": b, "cost": cost, "line": ln,
                               "cls": road_class(a, b, cost, node_type, node_county)})
        self.tree = STRtree([it["line"] for it in self.items]) if self.items else None
        self.node_type = node_type
        self.node_county = node_county

    def arriving(self, x, y, rad, place_id=None, seat=False, v2=False):
        """[{bearing_deg, class, to_id}] where each road meets the rim. v2: each record also
        carries to_type and is_seat_fort, and a road END inside the disc (not the place
        itself) adds a record at its direct bearing with inside: true (module docstring)."""
        from shapely.geometry import Point
        if self.tree is None:
            return []
        p = Point(x, y)
        rim = _rim(x, y, rad)
        out = []
        my_county = self.node_county.get(place_id) if place_id else None

        def rec(brg, it, to):
            r = {"bearing_deg": brg, "class": it["cls"], "to_id": to}
            if v2:
                tt = self.node_type.get(to)
                r["to_type"] = tt or ""
                r["is_seat_fort"] = bool(seat and tt == "Fortification" and my_county
                                         and self.node_county.get(to) == my_county)
            return r

        for i in self.tree.query(p.buffer(rad)):
            it = self.items[int(i)]
            ln = it["line"]
            if ln.distance(p) >= rad:
                continue
            sp = ln.project(p)
            named = set()
            for px, py in _crossings(ln, x, y, rad, rim):
                sc = ln.project(Point(px, py))
                to = it["b"] if sc > sp else it["a"]
                named.add(to)
                out.append(rec(round(bearing(x, y, px, py), 1), it, to))
            if not v2:
                continue
            # The line runs a -> b (Roads.__init__ turns each path so), so its first point is
            # a's end and its last b's.
            for end_id, (ex, ey) in ((it["a"], ln.coords[0]), (it["b"], ln.coords[-1])):
                if end_id == place_id or end_id in named:
                    continue
                dd = math.hypot(ex - x, ey - y)
                if dd < INSIDE_MIN or dd >= rad:
                    continue
                r = rec(round(bearing(x, y, ex, ey), 1), it, end_id)
                r["inside"] = True
                r["dist"] = _r(dd)
                out.append(r)
        out.sort(key=lambda r: (r["bearing_deg"], r["class"], r["to_id"]))
        return out


def road_class(a, b, cost, node_type, node_county):
    ta, tb = node_type.get(a), node_type.get(b)
    if ta in ("Mountain", "Highland Pass") or tb in ("Mountain", "Highland Pass"):
        return "pass"
    ca, cb = node_county.get(a), node_county.get(b)
    if cost == 1 and ta == "Fortification" and tb == "Fortification" and ca and cb and ca != cb:
        return "kings"
    if ca and cb and ca != cb:
        return "border"
    return "local"


def kings_road_of(roads):
    n = sum(1 for r in roads if r["class"] == "kings")
    return "through" if n >= 2 else ("ends" if n == 1 else None)


# --------------------------------------------------------------------------
# The map radius
# --------------------------------------------------------------------------
def tier3_kind(node_type, mult):
    if node_type == "Settlement":
        return "City" if mult >= 2.0 else "Town"
    return "Village"


def layout_seed(x, y):
    """generate_blob_and_buildings' own layout seed."""
    return int((x * 7919 + y * 5701) % 1000000)


def map_radius(node_type, mult, x, y):
    """The tier-3 map's half-width in map units, from the layout size the
    layout generator will roll for this place (size * 0.015 / 2)."""
    from db.test_tier3_voronoi import roll_settlement_parameters
    _n, size = roll_settlement_parameters(tier3_kind(node_type, mult), layout_seed(x, y))
    return size * 0.015 / 2.0


# --------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------
def coast_setting(water, x, y, terrain=None, coast_points=()):
    """water: a Terrain or VectorWater. coast_points: [(x, y, 'Cliffs'|'Beach')]."""
    d, brg, lake, wpt = water.water_at(x, y)
    if d is None or d > COAST_RECORD:
        return None
    kind = "shore"
    if wpt is not None:
        wx, wy = wpt
        best = None
        for cx, cy, ck in coast_points:
            dd = math.hypot(cx - wx, cy - wy)
            if dd <= COAST_POINT_NEAR and (best is None or dd < best[0]):
                best = (dd, ck)
        if best is not None:
            kind = "cliff" if best[1] == "Cliffs" else "beach"
        elif terrain is not None:
            span = math.hypot(x - wx, y - wy)
            if span > 1e-6:
                t = min(1.0, COAST_KIND_INLAND / span)
                hs = terrain.height(wx + (x - wx) * t, wy + (y - wy) * t)
            else:
                hs = terrain.height(x, y)
            kind = "cliff" if hs >= CLIFF_H else ("beach" if hs <= BEACH_H else "shore")
    return {"dist": _r(d), "bearing_deg": _r(brg, 1), "kind": kind, "lake": bool(lake)}


def relief_setting(terrain, x, y):
    if terrain is None:
        return {"elevation": None, "relief8": None, "slope": None, "aspect_deg": None,
                "hilltop": False}
    h = terrain.height(x, y)
    rel8, hilltop = terrain.ground(x, y)
    return {"elevation": _r(h), "relief8": _r(rel8), "slope": _r(terrain.slope(x, y), 3),
            "aspect_deg": _r(terrain.aspect(x, y), 1), "hilltop": hilltop}


def mountains_setting(mountain_tree, mountain_polys, x, y):
    from shapely.geometry import Point
    from shapely.ops import nearest_points
    if mountain_tree is None or not mountain_polys:
        return None
    p = Point(x, y)
    idx, dist = mountain_tree.query_nearest(p, return_distance=True)
    if len(idx) == 0:
        return None
    d = float(dist[0])
    if d > MOUNTAIN_RECORD:
        return None
    poly = mountain_polys[int(idx[0])]
    if d <= 0.0:
        return {"dist": 0.0, "bearing_deg": None}
    q = nearest_points(poly, p)[0]
    return {"dist": _r(d), "bearing_deg": _r(bearing(x, y, q.x, q.y), 1)}


def topographic_setting(x, y, rad, water, terrain, rivers, woods, mountain_tree, mountain_polys,
                        coast_points=(), v2=False):
    """Everything about the ground: coast, river, relief, woods, mountains. v2: the v 2
    record (a new world's town or village); the default is the v 1 record exactly."""
    relief = relief_setting(terrain, x, y)
    rel8 = relief["relief8"]
    on_hills = bool(rel8 is not None and rel8 >= HILLS_REL8)
    wd = woods.setting(x, y, rad, terrain)
    open_ = bool(wd["density"] < OPEN_WOODS and not on_hills)
    out = {
        "v": SCHEMA_VERSION_V2 if v2 else SCHEMA_VERSION,
        "map_radius": _r(rad),
        "coast": coast_setting(water, x, y, terrain, coast_points),
        "river": river_setting(rivers, x, y, rad, v2=v2),
        "relief": relief,
        "on_hills": on_hills,
        "woods": wd,
        "open": open_,
        "mountains": mountains_setting(mountain_tree, mountain_polys, x, y),
    }
    if v2:
        out["wetland"] = woods.wetland(x, y, rad)   # CT-S: fen/marsh ground (the v 1 record never carries it)
    return out


def network_setting(roads, x, y, rad, place_id=None, seat=False, v2=False):
    """roads + kings_road. kings_road counts the RIM crossings only (a v 2 inside-the-disc
    record is a road's end, not a crossing: 'ends' still means one King's Road crossing)."""
    arr = roads.arriving(x, y, rad, place_id=place_id, seat=seat, v2=v2)
    out = {"roads": arr, "kings_road": kings_road_of([r for r in arr if not r.get("inside")])}
    if v2 and CROSSING_RULE >= 2:
        out["crossing_rule"] = int(CROSSING_RULE)     # (X1) the marker; an older setting lacks it
    return out


# The square (m) a seat town keeps for its castle, by the fort's tier (castle_tier.tier_of; the
# user, P4a fix F4: a small keep does not need the 160 m a royal castle does). P4c fits a town
# castle's curtain and bailey INSIDE this reservation: its rooms unchanged, its bailey tighter in
# a town than in open country, as real town castles were. The top tiers are the castle grammar's
# widest plan (castle_grammar.curtain.EXTENT_CAP, 150 m) and a 10 m margin.
CASTLE_RESERVE_BY_TIER = {1: 70.0, 2: 100.0, 3: 130.0, 4: 160.0, 5: 160.0}


def castle_reserve_m(tier):
    """The castle's reservation in its seat town (CASTLE_RESERVE_BY_TIER), tier clamped 1..5."""
    return float(CASTLE_RESERVE_BY_TIER[max(1, min(5, int(tier)))])


def castle_setting(blob, x, y, fort, county=None, player_seat=False):
    """setting['castle'] for a seat town whose castle is joined or citadel, else None (P4a).
    The bearing and distance come from the fort node's own position: a joined castle stands at
    0.95..1.10 map radii (place_siting.SEAT_JOINED_DIST), where no road record names it. Pure,
    no database and no castle plan (the plan needs the household, made after the towns are
    drawn): `grounds_m` is castle_reserve_m(tier); `tier` is the tier castle_tier.castle_tier will
    give the fort in play, by the same rule (castle_tier.tier_of) on the titles the forge
    seats there (castle_tier.forge_titles: the county's flags; `player_seat` for the player's
    own county). Forge and lazy read the same stored record, so both draw the same town."""
    b = blob if isinstance(blob, dict) else {}
    form = b.get("seat_form")
    if form not in ("joined", "citadel") or not isinstance(fort, dict):
        return None
    try:
        fx, fy, x, y = float(fort["x"]), float(fort["y"]), float(x), float(y)
    except (KeyError, TypeError, ValueError):
        return None
    from db import castle_tier as ct
    c = county if isinstance(county, dict) else {}
    titles = ct.forge_titles(bool(c.get("is_kingdom_capital")), bool(c.get("is_duchy_capital")),
                             bool(player_seat))
    tier = ct.tier_of(titles, ct.fort_kind(fort.get("blob")), str(fort.get("name") or ""))
    return {"form": form, "fort_id": str(fort.get("id") or b.get("seat_fort_id") or ""),
            "bearing_deg": _r(bearing(x, y, fx, fy), 1), "dist": _r(math.hypot(fx - x, fy - y)),
            "grounds_m": castle_reserve_m(tier), "tier": tier,
            "fit_rule": CASTLE_FIT_RULE}   # FIT-2 scope marker: the square is the castle's CEILING; a record without it draws today's square


# The most ground (m) a castle's grounds can take, by tier (P4c C1): the castle plan's widest
# grounds for that tier, so the fort's setting always covers what is built.
FORT_GROUNDS_BY_TIER = {1: 160.0, 2: 260.0, 3: 300.0, 4: 330.0, 5: 330.0}


def fort_map_radius(tier):
    """A fort setting's map radius in map units: the tier's widest grounds (metres) converted
    exactly as map_radius converts a town's layout size (size * 0.015 / 2)."""
    return FORT_GROUNDS_BY_TIER[max(1, min(5, int(tier)))] * 0.015 / 2.0


def estate_m(tier):
    """(PLAN_ESTATES) A lone fort's estate side (m) by tier."""
    return ESTATE_M_BY_TIER[max(1, min(5, int(tier)))]


def fort_setting(fort, county, player_seat, water, terrain, rivers, woods, mountain_tree,
                 mountain_polys, coast_points, roads, lone=False):
    """The setting record of ANY Fortification at forge (P4c C1): the very topographic and
    network records a town gets (v 2), over the castle's own radius. The tier is the one shared
    rule (castle_tier.tier_of on castle_tier.forge_titles). Pure; no rng; None if the fort has
    no position. Nothing reads it yet (C2 lays the castle on it); an old world has none.
    (PLAN_ESTATES §2) `lone` (no town joint, no fit pre-joint) with ESTATE_RULE >= 2: the fort is an ESTATE - its
    records are read over the estate's radius and it carries `estate_rule` and `estate_m`."""
    if not isinstance(fort, dict) or fort.get("x") is None or fort.get("y") is None:
        return None
    from db import castle_tier as ct
    c = county if isinstance(county, dict) else {}
    titles = ct.forge_titles(bool(c.get("is_kingdom_capital")), bool(c.get("is_duchy_capital")),
                             bool(player_seat))
    tier = ct.tier_of(titles, ct.fort_kind(fort.get("blob")), str(fort.get("name") or ""))
    x, y = float(fort["x"]), float(fort["y"])
    est = bool(lone) and ESTATE_RULE >= 2
    rad = estate_m(tier) * 0.015 / 2.0 if est else fort_map_radius(tier)
    st = topographic_setting(x, y, rad, water, terrain, rivers, woods, mountain_tree,
                             mountain_polys, coast_points, v2=True)
    st.update(network_setting(roads, x, y, rad, place_id=fort.get("id"), seat=False, v2=True))
    st["site"] = "fort"
    st["seat"] = False
    st["tier"] = tier
    st["grounds_m"] = FORT_GROUNDS_BY_TIER[tier]
    st["crown_rule"] = CROWN_RULE        # (FIT-1a) the keep takes the crown (castle_site._crown); an older fort lacks it
    if est:
        st["estate_rule"], st["estate_m"] = ESTATE_RULE, estate_m(tier)
        st["crown_rule"] = max(CROWN_RULE, 2)      # (E1 review: an estate is a rule-2 lone castle - estate.marked's gate)
    return st

def legacy_flags(setting):
    """The five has_* booleans every old reader keeps reading, from the record."""
    coast = setting.get("coast")
    river = setting.get("river")
    mtn = setting.get("mountains")
    return {
        "has_sea": bool(coast is not None and coast["dist"] is not None and coast["dist"] <= HAS_SEA_DIST),
        "has_river": bool(river is not None and (river["through"] or river["dist"] <= HAS_RIVER_DIST)),
        "has_mountain": bool(mtn is not None and mtn["dist"] <= HAS_MOUNTAIN_DIST),
        "has_forest": bool(setting["woods"]["density"] >= FOREST_DENSITY),
        "has_plains": bool(setting["open"]),
    }


def elevation_type(blob):
    """Tier 3's elevation_type for a place: from `setting.on_hills` when the
    place has a setting, else the old has_mountain reading. None-safe."""
    b = blob if isinstance(blob, dict) else {}
    st = b.get("setting")
    if isinstance(st, dict) and "on_hills" in st:
        return "hills" if st.get("on_hills") else "plains"
    return "hills" if b.get("has_mountain") else "plains"


def world_river_course_rule(conn):
    """The world's river course rule (GameState.river_course_rule), read-only. 1 for a world
    born before Rivers I (no column, or no value) and on any error."""
    try:
        r = conn.execute("MATCH (g:GameState) RETURN coalesce(g.river_course_rule, 1) "
                         "ORDER BY g.id LIMIT 1")
        if r.has_next():
            v = r.get_next()[0]
            return int(v) if v is not None else 1
    except Exception:
        pass
    return 1
