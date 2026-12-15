"""County landmark siting (County Atlas epic, phase 2, 2026-10-04) -- the ONE
place that decides WHERE a county's wilderness points, their structures and
its mine stand.

Until now poi_generator Pass 3 dropped every wilderness point at a random spot
in the county polygon and only THEN drew its biome from the county-wide flags,
so a Beach could stand a day's ride inland and a Foothills point on the
lowland; and every wilderness child Structure (Lighthouse, Watermill, Overgrown
Ruins...) was minted at the county CENTRE -- on the castle. Mines were random
points too. This module sites each kind by what it IS:

  Coastline / Beach / Cliffs   on the sea shore, inset 2.7-3.7 units toward
                               land -- clear of the coastal erosion
                               export_terrain applies (it blurs the land mask,
                               sigma 1.5, and sinks everything past it; on a
                               low shore the waterline sits ~1.8-2.1 units in, on a
                               promontory further), so the point stays on dry
                               land. Cliffs prefer the stretches farthest from
                               any river mouth.
  Riverbank / Wetlands         1.5-2.0 units off the river line, either bank,
                               never on it: the atlas draws the water up to
                               1.5 units a side at full flow (valleys.ts
                               RIVER_HW), so the user's "1-2 units" is taken
                               from its dry end.
  Foothills / Mountainside     the part of the county nearest its Mountain
  and Mines                    neighbour(s), inset >= 2 units. Mountainside and
                               mines hug the range; Foothills (and Hills, when
                               a mountain neighbour exists) take the wider side.
  child Structures             their parent's point plus 0.8-2.0 units in a
                               crc32-keyed direction, kept on land and out of
                               the water if the parent stood out of it.

WATER IS WATER (10-04 fix): EVERY point this module returns -- and every point
poi_generator places for a base biome -- stands >= WATER_INSET from any stretch
of the county's edge that faces water. "Faces water" is read from the terrain,
not from the node types: export_terrain draws only County and Mountain polygons
as land, so a Sea cell, a Lake cell (a Sea component the map generator renamed
'Lake') and a gap between polygons are all the same thing -- non-land -- and the
boundary of the land (the county and the land round it) is the water-facing edge
(`build_wet`): a coast may run round a NEIGHBOUR's corner to within a few units
of this county's ground. A Lake is therefore water for the inset rule
but NOT a shore for coast-type siting (the biome pool a county draws from is
decided on Sea alone, in poi_generator Pass 1).

A kind the county cannot supply (a sea county whose shore is a sliver, a river
that never crosses its polygon, no room left at the 6-unit spacing) returns
None and `site_wild` falls the biome back to a BASE type rather than siting a
Beach inland.

PURE: shapely and arithmetic only. Every choice is keyed -- zlib.crc32 over a
stable string, mixed -- so NOTHING here draws from `random` or `np.random`,
and the same inputs give the same points. The CALLER keys on the county's
name and centre plus a slot index, never on its id: ids are uuid4, minted fresh
on every forge.

`coast_coords` in poi_generator (polygon vertices within 12 units of a Sea
node's CENTRE) is deliberately not used here: a sea cell is as big as a county,
so no vertex is ever that close and the list is empty in nearly every world.
The shore is derived from the polygons instead -- the part of the county's
exterior ring that faces a Sea neighbour and no land neighbour, which is
exactly what export_terrain drowns.
"""
import math
import zlib

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points, unary_union

# Spacing between a county's points (the 6.0 poi_generator always used).
MIN_DIST = 6.0
# export_terrain's coastal erosion, as the inset from ANY polygon edge the
# older rules keep (rivers, children): land within this of the edge is at (or
# under) the waterline on a straight, high shore.
LAND_INSET = 1.5
# Land within this of an edge that faces WATER (sea, lake, any gap in the land)
# is at, or under, the waterline once export_terrain has blurred and eroded the
# coast. Measured on three forged worlds (the exported heightmap against the
# distance to the nearest water): the height reaches <= 0 up to ~1.8 units in,
# <= 0.25 up to ~2.3 and <= 0.5 up to ~2.5 -- one low bay head sat at -0.49 two
# units in -- and further at a promontory's tip. A point is placed >= this far
# from every water-facing edge, which leaves it a half-unit of height clear of
# the water on every shore measured.
WATER_INSET = 2.6
# A coast point's inset from the shore: WATER_INSET plus a margin for the
# approximated arcs of a buffered polygon, up to the "still on the coast" end.
COAST_INSET = (2.7, 3.7)
SHORE_MIN = 3.0            # a shore shorter than this is a corner, not a coast
NEAR_LAND = 8.0            # land polygons this close to a county shape its water edge
_REGION_PAD = 0.05         # the water's margin, grown for region (buffer) work
# A river-bank point's offset from the line, and the clearance the water needs.
BANK_OFFSET = (1.5, 2.0)
BANK_CLEAR = 1.5
# A mountain-side point's inset from the polygon edge.
MOUNTAIN_INSET = 2.0
# How far from the mountain, as a share of the county's width, the "mountain
# side" reaches (and never less than _BAND_FLOOR units).
MOUNTAIN_BAND = {"Mountainside": 0.2, "Mine": 0.2, "Foothills": 0.4, "Hills": 0.4,
                 "Mine.wider": 0.4, "Mine.widest": 0.6}
# A mine tries these in turn (each reaching further from the range).
MINE_REACH = ("Mine", "Mine.wider", "Mine.widest")
_BAND_FLOOR = 8.0
# A child structure's offset from its parent's point.
CHILD_OFFSET = (0.8, 2.0)
# A structure moved out of a town: the same offsets first, then wider ones (a
# parent deep inside a city's blob needs up to the blob's own reach).
RESITE_WIDER = (2.6, 3.4, 4.2, 5.0, 6.0, 7.5, 9.0)
# What the county map treats as "inside" a place (places/towns.ts `contains`,
# places/castles.ts CASTLE_RADIUS + 0.3): the town's own rings, or a disk about
# its centre. A structure there is stacked under the town (drawn with no model).
TOWN_DISK = {"Settlement": 3.2, "Village": 2.2, "Fortification": 5.8}
# How far clear of a town's rings a re-sited structure is put.
TOWN_MARGIN = 1.0

COAST_BIOMES = ("Coastline", "Beach", "Cliffs")
RIVER_BIOMES = ("Riverbank", "Wetlands")
MOUNTAIN_BIOMES = ("Foothills", "Mountainside")
GEO_BIOMES = COAST_BIOMES + RIVER_BIOMES + MOUNTAIN_BIOMES

_EPS = 1e-6


# ---------------------------------------------------------------------------
# Keyed "randomness" -- crc32, mixed (crc32 alone is linear: keys that differ
# in one character differ by the same bit-mask whatever their prefix, which
# would make every county's second try a copy of its first).
# ---------------------------------------------------------------------------

def unit(key):
    """A float in [0, 1) that depends only on `key`."""
    h = zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    h ^= h >> 16
    return h / 4294967296.0


def _between(lo_hi, key):
    lo, hi = lo_hi
    return lo + (hi - lo) * unit(key)


def county_key(name, x, y):
    """The stable prefix for a county's keys: name and centre, never its id."""
    return f"{name}|{float(x):.2f}|{float(y):.2f}"


def fallback_biome(base_biomes, key):
    """The base type a geo biome falls back to when the county cannot site it."""
    return base_biomes[int(unit(f"{key}|fallback") * len(base_biomes)) % len(base_biomes)]


# ---------------------------------------------------------------------------
# The county as geometry
# ---------------------------------------------------------------------------

def _line_parts(geom):
    """The LineStrings inside whatever shapely handed back."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if hasattr(geom, "geoms"):
        out = []
        for g in geom.geoms:
            out.extend(_line_parts(g))
        return out
    return []


def _along(parts, s):
    """The point `s` units along the concatenated parts."""
    for p in parts:
        if s <= p.length:
            return p.interpolate(s)
        s -= p.length
    return Point(parts[-1].coords[-1])


def _one_polygon(poly):
    """A single valid Polygon: a bow-tie polygon is repaired, and the largest
    piece kept if the repair splits it."""
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    return poly


def build_shore(poly, sea_polys, land_polys, tol=0.05):
    """The stretches of `poly`'s exterior that face the sea: shared with a Sea
    neighbour, and not with a land neighbour (a County or Mountain). Returns a
    list of LineStrings."""
    if not sea_polys:
        return []
    sea = unary_union([p.buffer(tol) for p in sea_polys])
    shore = LineString(poly.exterior.coords).intersection(sea)
    if land_polys:
        shore = shore.difference(unary_union([p.buffer(tol) for p in land_polys]))
    return [p for p in _line_parts(shore) if p.length > 0.2]


def land_near(poly, land_items, own_id=None, reach=NEAR_LAND):
    """The land polygons (counties and mountains) within `reach` of `poly`,
    `own_id` left out: `land_items` is [(id, polygon)]. Not just the BORDERS
    neighbours -- a coast can run round a neighbour's corner to within a few
    units of this county's ground."""
    minx, miny, maxx, maxy = poly.bounds
    out = []
    for i, p in land_items:
        if i == own_id:
            continue
        bx0, by0, bx1, by1 = p.bounds
        if bx1 < minx - reach or bx0 > maxx + reach or by1 < miny - reach or by0 > maxy + reach:
            continue
        if p.distance(poly) <= reach:
            out.append(p)
    return out


def build_wet(poly, land_polys, tol=0.05):
    """The edge of every WATER near the county: the boundary of the LAND -- the
    county and the land polygons round it (`land_near`), each grown by `tol` so a
    hairline between neighbours closes -- kept within WATER_INSET + 1 of the
    county. That is the sea shore, a lake's shore (a hole in the land), the edge of
    any gap between polygons, and a NEIGHBOUR's coast that comes within reach of
    this county's ground: export_terrain draws only County and Mountain polygons
    as land, so whatever is not one of them is water. Returns a list of
    LineStrings."""
    reach = poly.buffer(WATER_INSET + 1.0)
    land = unary_union([poly.buffer(tol)] + [p.buffer(tol) for p in land_polys])
    return [p for p in _line_parts(land.boundary.intersection(reach)) if p.length > _EPS]


class CountyGeo:
    """Everything the siting rules read about one county, derived once.

    poly            the county polygon
    sea_polys       its Sea neighbours' polygons
    land_polys      the County and Mountain polygons round it (`land_near`; at
                    least its neighbours): the shore is what faces sea and NO
                    land; the WET edge is the boundary of all the land together
                    -- sea, lake or gap, this county's own or a neighbour's
    river_paths     [[(x, y), ...], ...] -- the rivers that run through it
    mountain_polys  its Mountain neighbours' polygons
    """

    def __init__(self, poly, sea_polys=(), land_polys=(), river_paths=(), mountain_polys=()):
        self.poly = _one_polygon(poly)
        self.area = float(self.poly.area)
        self.extent = math.sqrt(max(self.area, 1.0))
        self._inner = {}
        self._dry = {}
        self._zone = {}
        sea_polys = list(sea_polys)
        land_polys = list(land_polys)

        self.shore = build_shore(self.poly, sea_polys, land_polys)
        self.shore_len = sum(p.length for p in self.shore)

        # Water of any kind: its edge, and the margin a point must keep from it.
        self.wet = build_wet(self.poly, land_polys)
        self._wet_geom = unary_union(self.wet) if self.wet else None
        self._wet_zone = (self._wet_geom.buffer(WATER_INSET + _REGION_PAD)
                          if self._wet_geom is not None else None)

        rivers = [LineString([(float(x), float(y)) for x, y in path])
                  for path in river_paths if len(path) >= 2]
        self.river_geom = unary_union(rivers) if rivers else None
        # The river's stretches inside the county: (x0, y0, x1, y1, length).
        self.river_segs = []
        for ln in rivers:
            cs = list(ln.coords)
            for (x0, y0), (x1, y1) in zip(cs, cs[1:]):
                seg_len = math.hypot(x1 - x0, y1 - y0)
                if seg_len > 0.05 and self.poly.contains(Point((x0 + x1) / 2.0, (y0 + y1) / 2.0)):
                    self.river_segs.append((x0, y0, x1, y1, seg_len))
        self.river_len = sum(s[4] for s in self.river_segs)

        mps = [_one_polygon(p) for p in mountain_polys]
        self.mountains = unary_union(mps) if mps else None

    def inner(self, d):
        """The county shrunk by `d` units: every point in it is at least `d`
        from the polygon edge."""
        k = round(d, 2)
        if k not in self._inner:
            self._inner[k] = self.poly.buffer(-k)
        return self._inner[k]

    def dry_inner(self, d=0.0):
        """`inner(d)` with the water's margin cut away: every point in it is
        >= d from every edge AND >= WATER_INSET from every edge that faces water
        (a sea, a lake, any gap in the land). d = 0 is the county's dry ground."""
        k = round(d, 2)
        if k not in self._dry:
            g = self.inner(k) if k > 0 else self.poly
            if self._wet_zone is not None and not g.is_empty:
                g = g.difference(self._wet_zone)
            self._dry[k] = g
        return self._dry[k]

    def is_dry(self, pt):
        """Is the point >= WATER_INSET from every edge that faces water?"""
        return self._wet_geom is None or self._wet_geom.distance(pt) >= WATER_INSET - _EPS

    def on_land(self, pt):
        """Inside the polygon, clear of the terrain's coastal erosion, and out
        of the water's margin."""
        return (self.poly.contains(pt) and self.poly.exterior.distance(pt) >= LAND_INSET - _EPS
                and self.is_dry(pt))

    def mountain_zone(self, kind):
        """The part of the county (inset MOUNTAIN_INSET, out of the water's
        margin) nearest the mountains: within a band of the nearest it comes.
        None with no mountain."""
        if self.mountains is None:
            return None
        if kind not in self._zone:
            inner = self.dry_inner(MOUNTAIN_INSET)
            zone = None
            if not inner.is_empty:
                d0 = inner.distance(self.mountains)
                band = max(_BAND_FLOOR, MOUNTAIN_BAND.get(kind, 0.4) * self.extent)
                zone = inner.intersection(self.mountains.buffer(d0 + band))
                if zone.is_empty or zone.area < 1.0:
                    zone = None
            self._zone[kind] = zone
        return self._zone[kind]


def _clear(x, y, occupied, min_dist):
    return all(math.hypot(x - ox, y - oy) >= min_dist for ox, oy in occupied)


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------

def site_coast_point(geo, key, occupied, biome="Coastline", min_dist=MIN_DIST, tries=24):
    """(x, y) on the sea shore, inset 2.7-3.7 toward land; None if the county
    has no shore to speak of or no room on it."""
    if geo.shore_len < SHORE_MIN:
        return None
    cands = [(unit(f"{key}|s{i}") * geo.shore_len,
              round(_between(COAST_INSET, f"{key}|d{i}"), 1)) for i in range(tries)]
    if biome == "Cliffs" and geo.river_geom is not None:
        # Cliffs, not an estuary's strand: farthest from a river first.
        cands.sort(key=lambda c: -geo.river_geom.distance(_along(geo.shore, c[0])))
    for s, d in cands:
        inner = geo.inner(d)
        if inner.is_empty:
            continue
        pt = nearest_points(inner, _along(geo.shore, s))[0]
        if not geo.on_land(pt):
            continue
        # Still ON the coast: a sharp corner of the shore can push the nearest
        # inland point further than the inset.
        if min(p.distance(pt) for p in geo.shore) > COAST_INSET[1] + 0.2:
            continue
        if _clear(pt.x, pt.y, occupied, min_dist):
            return (pt.x, pt.y)
    return None


def site_river_point(geo, key, occupied, min_dist=MIN_DIST, tries=40):
    """(x, y) 1.5-2.0 units beside a river that runs through the county, on
    one bank or the other, never on the line; None if no river crosses it."""
    if not geo.river_segs:
        return None
    inner = geo.dry_inner(LAND_INSET)
    for i in range(tries):
        s = unit(f"{key}|r{i}") * geo.river_len
        for x0, y0, x1, y1, seg_len in geo.river_segs:
            if s <= seg_len:
                break
            s -= seg_len
        t = min(1.0, s / seg_len)
        px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        nx, ny = -(y1 - y0) / seg_len, (x1 - x0) / seg_len
        off = _between(BANK_OFFSET, f"{key}|o{i}")
        side = 1.0 if unit(f"{key}|b{i}") < 0.5 else -1.0
        for sd in (side, -side):
            pt = Point(px + sd * nx * off, py + sd * ny * off)
            if (inner.contains(pt)
                    and geo.river_geom.distance(pt) >= BANK_CLEAR - _EPS
                    and _clear(pt.x, pt.y, occupied, min_dist)):
                return (pt.x, pt.y)
    return None


def site_mountain_point(geo, key, occupied, kind="Mountainside", min_dist=MIN_DIST, tries=80,
                        avoid=None):
    """(x, y) on the county's mountain side, inset >= 2; None if the county has
    no mountain neighbour or no room on that side. `kind` is the biome (or
    "Mine"): it sets how far from the range "the mountain side" reaches. `avoid`
    is a geometry (the towns' footprints) the point must stay out of."""
    zone = geo.mountain_zone(kind)
    if zone is None:
        return None
    if avoid is not None and not avoid.is_empty:
        zone = zone.difference(avoid)
        if zone.is_empty or zone.area < 1.0:
            return None
    minx, miny, maxx, maxy = zone.bounds
    for i in range(tries):
        pt = Point(minx + unit(f"{key}|x{i}") * (maxx - minx),
                   miny + unit(f"{key}|y{i}") * (maxy - miny))
        if zone.contains(pt) and _clear(pt.x, pt.y, occupied, min_dist):
            return (pt.x, pt.y)
    rp = zone.representative_point()
    if _clear(rp.x, rp.y, occupied, min_dist):
        return (rp.x, rp.y)
    return None


def site_mine_point(geo, key, occupied, min_dist=MIN_DIST, avoid=None):
    """A mine hugs the range; when the strip along it is full (the wilderness
    points were sited first), the mountain side is widened a step at a time."""
    for kind in MINE_REACH:
        pt = site_mountain_point(geo, f"{key}|{kind}", occupied, kind, min_dist, avoid=avoid)
        if pt is not None:
            return pt
    return None


def site_wild(geo, biome, key, occupied, base_biomes, min_dist=MIN_DIST):
    """Site one wilderness point. Returns (biome, (x, y) or None).

    A geo biome the county cannot supply comes back as a BASE biome (keyed
    choice); a None point means "no rule for this biome here" and the caller
    places it as it always did (a random point in the polygon -- kept out of
    the water's margin, `CountyGeo.dry_inner(0)`). Hills take the mountain
    side when the county has a mountain neighbour."""
    def _site(b):
        k = f"{key}|{b}"
        if b in COAST_BIOMES:
            return site_coast_point(geo, k, occupied, b, min_dist)
        if b in RIVER_BIOMES:
            return site_river_point(geo, k, occupied, min_dist)
        if b in MOUNTAIN_BIOMES or b == "Hills":
            return site_mountain_point(geo, k, occupied, b, min_dist)
        return None

    pt = _site(biome)
    if pt is None and biome in GEO_BIOMES:
        biome = fallback_biome(base_biomes, key)
        pt = _site(biome)
    return biome, pt


def _child_spots(parent, key, radii, tag):
    """The candidate spots round `parent`: for each radius, eight directions
    round from a keyed one (the same order every time)."""
    px, py = parent
    a0 = 2.0 * math.pi * unit(f"{key}|{tag}")
    for r in radii:
        for k in range(8):
            a = a0 + k * math.pi / 4.0
            yield px + r * math.cos(a), py + r * math.sin(a)


def _child_zone(geo, here):
    """Where a child of a parent standing at `here` may stand: as clear of the
    erosion and the water as the parent is. Clear of every edge by LAND_INSET
    and of water-facing edges by WATER_INSET if the parent is; else out of the
    water's margin alone (a parent near an inland border); else anywhere in the
    polygon (a parent that had to stand in the margin)."""
    inner = geo.dry_inner(LAND_INSET)
    if inner.contains(here):
        return inner
    dry = geo.dry_inner(0.0)
    if dry.contains(here):
        return dry
    return geo.poly


def site_child_point(geo, parent, key):
    """(x, y) for a wilderness structure: its parent's point plus 0.8-2.0 units
    in a keyed direction, kept inside the polygon -- and, if the parent stood
    clear of the erosion and the water, clear of them too (the parent's county
    edge by LAND_INSET, any water-facing edge by WATER_INSET). Tries eight
    directions round from the keyed one; the parent's own point if none fits."""
    px, py = parent
    here = Point(px, py)
    zone = _child_zone(geo, here)
    dry_of_river = (geo.river_geom is not None
                    and geo.river_geom.distance(here) >= BANK_CLEAR - _EPS)
    r0 = _between(CHILD_OFFSET, f"{key}|r")
    # The keyed offset first; in a squeeze (a thin strip between the river and
    # the coast) the shortest and the longest the rule allows.
    radii = (r0, CHILD_OFFSET[0], (CHILD_OFFSET[0] + CHILD_OFFSET[1]) / 2.0, CHILD_OFFSET[1])
    for cx, cy in _child_spots(parent, key, radii, "a"):
        pt = Point(cx, cy)
        if not zone.contains(pt):
            continue
        if dry_of_river and geo.river_geom.distance(pt) < BANK_CLEAR - _EPS:
            continue
        return (cx, cy)
    return (px, py)


def footprint(x, y, kind, rings=(), margin=TOWN_MARGIN):
    """The ground a place covers on the county map, grown by `margin`: its
    boundary rings (a town or village) and the disk about its centre the map
    treats as inside it (TOWN_DISK). `kind` is the node type."""
    disk = TOWN_DISK.get(kind, TOWN_DISK["Village"])
    parts = [Point(x, y).buffer(disk + margin)]
    for ring in rings or ():
        if len(ring) >= 3:
            g = Polygon(ring)
            if not g.is_valid:
                g = g.buffer(0)
            if not g.is_empty:
                parts.append(g.buffer(margin))
    return unary_union(parts)


def resite_child_point(geo, parent, key, avoid):
    """Another spot beside the same parent for a structure that came out inside
    `avoid` (a town's footprint): a different keyed direction and radius -- the
    child offsets 0.8-2.0 first, then wider ones up to 9 -- kept inside the
    polygon, out of the water's margin and off the river as `site_child_point`
    keeps them, and clear of `avoid`. None if nothing fits."""
    px, py = parent
    here = Point(px, py)
    zone = _child_zone(geo, here)
    dry_of_river = (geo.river_geom is not None
                    and geo.river_geom.distance(here) >= BANK_CLEAR - _EPS)
    r0 = _between(CHILD_OFFSET, f"{key}|tr")
    radii = (r0, CHILD_OFFSET[0], (CHILD_OFFSET[0] + CHILD_OFFSET[1]) / 2.0,
             CHILD_OFFSET[1]) + RESITE_WIDER
    for cx, cy in _child_spots(parent, key, radii, "ta"):
        pt = Point(cx, cy)
        if not zone.contains(pt):
            continue
        if dry_of_river and geo.river_geom.distance(pt) < BANK_CLEAR - _EPS:
            continue
        if avoid is not None and avoid.intersects(pt):
            continue
        return (cx, cy)
    return None


def keep_mine_out_of_towns(geo, feet, mine, mine_key, occupied):
    """Once a county's town and villages stand: the county's mine, if it came
    out inside one of the footprints in `feet`, is sited again along the range
    clear of them. `mine` is the node dict (or None), `occupied` the county's
    point list (the mine's entry in it follows it). Changed in place; draws
    nothing from `random`. Returns True if the mine moved."""
    feet = [f for f in feet if f is not None and not f.is_empty]
    if mine is None or not feet:
        return False
    here = Point(mine["x"], mine["y"])
    if not any(f.intersects(here) for f in feet):
        return False
    avoid = unary_union(feet)
    old = (mine["x"], mine["y"])
    rest = [p for p in occupied if p != old]
    pt = site_mine_point(geo, mine_key, rest, avoid=avoid)
    if pt is None:
        return False
    mine["x"], mine["y"] = pt
    occupied[:] = rest + [pt]
    return True


def keep_structs_out_of_towns(entries, feet):
    """Once EVERY county's towns, villages and castle stand (a footprint reaches
    over a county border, so the pass cannot be a county's own): each wilderness
    structure that came out inside one of the footprints in `feet` is moved to
    another keyed direction/radius round its parent. `entries` is
    [(node, parent (x, y), key, geo)] -- the node dict is changed in place, `geo`
    is its own county's. Draws nothing from `random`. Returns the number moved."""
    feet = [f for f in feet if f is not None and not f.is_empty]
    if not feet:
        return 0
    avoid = unary_union(feet)
    moved = 0
    for node, parent, key, geo in entries:
        if avoid.intersects(Point(node["x"], node["y"])):
            pt = resite_child_point(geo, parent, key, avoid)
            if pt is not None:
                node["x"], node["y"] = pt
                moved += 1
    return moved
