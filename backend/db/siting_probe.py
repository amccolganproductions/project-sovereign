"""County landmark SITING probe (County Atlas epic, phase 2, 2026-10-04).

Every wilderness point used to be a random spot in its county with the biome
drawn afterwards, every wilderness structure stood on the castle at the county
centre, and mines were random points. db/siting.py now sites each kind by what
it is (Beach on the shore, Riverbank beside the river, Foothills and mines on
the mountain side, structures beside their parent). Two tiers:

  A. SYNTHETIC -- the pure helpers on a hand-built county (a square with a sea
     edge, a river through it and a mountain on one side; an L-shaped island).
     Pure geometry, no world, no `random`.
  B. END TO END -- a few tiny real worlds run through MapGenerator and the real
     POIGenerator, the rules asserted on the output: no coast type inland, no
     river type off the river or on it, no mountain type or mine off the
     mountain side, no structure on its county's centre, every inn contained
     by its county, every wilderness road ending on its point.

10-04 fixes, asserted in both tiers: every wilderness point, structure and mine
stands >= WATER_INSET from any edge that faces water (a sea, a LAKE, a gap --
export_terrain draws only County and Mountain polygons as land, so the low
coasts, a promontory's tip and a lake shore drowned the old 1.5-unit inset), and
none stands inside a town's, a village's or the castle's footprint (what the
county map would stack under the place and draw no model for).

Settlement-setting epic (10-04), tier B: the worlds are run on their exported
heightfield as the forge runs them, and the CASTLE, TOWN and VILLAGE siting
(db/place_siting.py) is asserted too: a castle within 15 of its centroid, >= 6
from its edge and >= 6.5 from water, on higher ground than the median of its
candidates; every castle road ending on the castle; towns 9.5-25 from the
castle; villages 10-30 from the town and >= 6 apart (12 -> 9 -> 6); no place in
the coast band.

Pure python, no kuzu world, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\siting_probe.py
"""
import contextlib
import io
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from db import place_siting, site_rarity, sites, siting  # noqa: E402

PASSED = []
FAILED = []
EPS = 1e-6


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


BASE = ["Forest", "Plains", "Hills", "Scrubland"]

# ===========================================================================
# A. SYNTHETIC COUNTY
# ===========================================================================
# A 100 x 100 county. Sea to the west (shares the x = 0 edge), a county to the
# east and one to the south, a Mountain to the north (the y = 100 edge). A river
# runs from the south edge's neighbourhood up through the middle to the
# north-east, wholly inside.
SQ = box(0, 0, 100, 100)
SEA_W = box(-60, 0, 0, 100)
EAST = box(100, 0, 200, 100)
SOUTH = box(0, -100, 100, 0)
MOUNT_N = box(0, 100, 100, 160)
RIVER = [(30, 6), (35, 25), (55, 45), (60, 70), (75, 94)]


def full_geo():
    return siting.CountyGeo(SQ, sea_polys=[SEA_W], land_polys=[EAST, SOUTH, MOUNT_N],
                            river_paths=[RIVER], mountain_polys=[MOUNT_N])


def dist_to_edge(pt):
    return SQ.exterior.distance(Point(pt))


def run_siting(geo, biome, n, tag, base=BASE, occupied=None):
    """n successive points of one biome, the county's occupied list growing."""
    occ = list(occupied or [(50.0, 50.0)])
    out = []
    for i in range(n):
        b, pt = siting.site_wild(geo, biome, f"SQ|{tag}{i}", occ, base)
        out.append((b, pt))
        if pt is not None:
            occ.append(pt)
    return out, occ


print("--- A. synthetic county ---")
geo = full_geo()

# -- the shore is derived from the polygons: the sea-facing edge, no more ----
check("shore: only the sea-facing edge counts (length ~100)",
      abs(geo.shore_len - 100.0) < 0.5, f"shore_len={geo.shore_len}")
corner_sea = siting.CountyGeo(SQ, sea_polys=[box(-50, -50, 0, 0)], land_polys=[EAST, SOUTH, MOUNT_N])
check("shore: a sea that only touches a corner is no coast", corner_sea.shore_len < siting.SHORE_MIN)

# -- coast types ------------------------------------------------------------
for biome in siting.COAST_BIOMES:
    res, occ = run_siting(geo, biome, 8, biome)
    pts = [p for b, p in res if p is not None]
    check(f"{biome}: all 8 sited, none fell back",
          len(pts) == 8 and all(b == biome for b, _ in res), f"{res}")
    check(f"{biome}: inset COAST_INSET (2.7-3.7) from the coast, never nearer than the water inset (a low shore drowned 1.5-2.1)",
          all(siting.COAST_INSET[0] - EPS <= p[0] <= siting.COAST_INSET[1] + EPS for p in pts),
          f"{[round(p[0], 2) for p in pts]}")
    check(f"{biome}: on land, >= {siting.WATER_INSET} from the sea edge",
          all(SQ.contains(Point(p)) and dist_to_edge(p) >= siting.WATER_INSET - EPS for p in pts))
    check(f"{biome}: spacing of 6 honoured between its points",
          all(math.hypot(a[0] - b2[0], a[1] - b2[1]) >= siting.MIN_DIST - EPS
              for i, a in enumerate(pts) for b2 in pts[:i]))
    check(f"{biome}: never within 6 of the occupied keep point",
          all(math.hypot(p[0] - 50.0, p[1] - 50.0) >= siting.MIN_DIST - EPS for p in pts))

# Cliffs prefer stretches far from a river (an estuary is a strand, not a cliff).
RIVER_MOUTHY = [(1.0, 20), (20, 24), (40, 24)]   # a river reaching the sea at y = 20
geo_mouth = siting.CountyGeo(SQ, sea_polys=[SEA_W], land_polys=[EAST, SOUTH, MOUNT_N],
                             river_paths=[RIVER_MOUTHY])
cliff_d = [geo_mouth.river_geom.distance(Point(p)) for b, p in run_siting(geo_mouth, "Cliffs", 1, "m")[0]]
check("Cliffs: sited well off the river mouth (>= 30 units from the river)",
      cliff_d[0] >= 30.0, f"{cliff_d}")

# -- river types ------------------------------------------------------------
river_line = LineString(RIVER)
sides = set()
for biome in siting.RIVER_BIOMES:
    res, occ = run_siting(geo, biome, 10, biome)
    pts = [p for b, p in res if p is not None]
    check(f"{biome}: all 10 sited, none fell back",
          len(pts) == 10 and all(b == biome for b, _ in res), f"{res}")
    ds = [river_line.distance(Point(p)) for p in pts]
    check(f"{biome}: 1-2.5 units from the river and never on it",
          all(1.0 <= d <= 2.5 for d in ds), f"{[round(d, 2) for d in ds]}")
    check(f"{biome}: inside the county, clear of the erosion, >= {siting.WATER_INSET} from the sea edge",
          all(SQ.contains(Point(p)) and dist_to_edge(p) >= siting.LAND_INSET - EPS
              and p[0] >= siting.WATER_INSET - EPS for p in pts))
    for p in pts:
        # which bank: sign of the cross product against the nearest segment
        near = river_line.interpolate(river_line.project(Point(p)))
        seg = min(zip(RIVER, RIVER[1:]),
                  key=lambda s: LineString(s).distance(Point(p)))
        cross = (seg[1][0] - seg[0][0]) * (p[1] - near.y) - (seg[1][1] - seg[0][1]) * (p[0] - near.x)
        sides.add(cross > 0)
check("river types: both banks are used", sides == {True, False}, f"{sides}")

# -- mountain types and mines -----------------------------------------------
for kind, band in (("Mountainside", 20.0), ("Foothills", 40.0), ("Hills", 40.0)):
    res, occ = run_siting(geo, kind, 8, kind)
    pts = [p for b, p in res if p is not None]
    check(f"{kind}: all 8 sited on the mountain side",
          len(pts) == 8 and all(b == kind for b, _ in res), f"{res}")
    check(f"{kind}: within {band:g} of the mountain, inset >= 2 from the edge, >= {siting.WATER_INSET} from the sea edge",
          all(100.0 - p[1] <= band + 2.0 + EPS and dist_to_edge(p) >= siting.MOUNTAIN_INSET - EPS
              and p[0] >= siting.WATER_INSET - EPS
              for p in pts), f"{[tuple(round(v, 1) for v in p) for p in pts]}")
mine_pts = []
occ_m = [(50.0, 50.0)]
for i in range(4):
    p = siting.site_mine_point(geo, f"SQ|mine{i}", occ_m)
    if p is not None:
        occ_m.append(p)
        mine_pts.append(p)
check("mines: sited on the mountain side (y >= 78), inset >= 2, >= the water inset from the sea edge",
      len(mine_pts) == 4 and all(p[1] >= 78.0 - EPS and dist_to_edge(p) >= 2.0 - EPS
                                 and p[0] >= siting.WATER_INSET - EPS for p in mine_pts),
      f"{mine_pts}")

# -- child structures -------------------------------------------------------
parents = {}
for biome in ("Beach", "Riverbank", "Foothills"):
    parents[biome] = run_siting(geo, biome, 1, "par")[0][0][1]
inner15 = SQ.buffer(-siting.LAND_INSET)
for biome, par in parents.items():
    kids = [siting.site_child_point(geo, par, f"SQ|kid{biome}{i}") for i in range(20)]
    ds = [math.hypot(k[0] - par[0], k[1] - par[1]) for k in kids]
    check(f"child of a {biome} point: 0.8-2.0 units from its parent",
          all(0.8 - EPS <= d <= 2.0 + EPS for d in ds), f"{[round(d, 2) for d in ds]}")
    check(f"child of a {biome} point: inside the county, on land, >= {siting.WATER_INSET} from the sea edge",
          all(inner15.contains(Point(k)) and k[0] >= siting.WATER_INSET - EPS for k in kids))
    check(f"child of a {biome} point: not stacked on one spot",
          len({(round(k[0], 3), round(k[1], 3)) for k in kids}) > 10)
river_kids = [siting.site_child_point(geo, parents["Riverbank"], f"SQ|rk{i}") for i in range(20)]
check("child of a Riverbank point: out of the water (>= 1.5 from the river)",
      all(river_line.distance(Point(k)) >= siting.BANK_CLEAR - EPS for k in river_kids))
check("child: a parent with no room still gets a point (its own)",
      siting.site_child_point(siting.CountyGeo(box(0, 0, 3, 3)), (1.5, 1.5), "tiny") is not None)

# -- fallback when the county lacks the feature ------------------------------
bare = siting.CountyGeo(SQ)       # no sea, no river, no mountain
for biome in siting.GEO_BIOMES:
    b, pt = siting.site_wild(bare, biome, f"SQ|bare{biome}", [(50.0, 50.0)], BASE)
    check(f"fallback: {biome} in a county without the feature becomes a base biome",
          b in BASE and pt is None, f"{b} {pt}")
b, pt = siting.site_wild(bare, "Hills", "SQ|hills", [(50.0, 50.0)], BASE)
check("fallback: Hills with no mountain neighbour stay Hills, placed anywhere (None)",
      b == "Hills" and pt is None)
b, pt = siting.site_wild(geo, "Hills", "SQ|hills", [(50.0, 50.0)], BASE)
check("Hills with a mountain neighbour take its side", b == "Hills" and pt is not None and pt[1] >= 58.0)
check("fallback: no mine without a mountain", siting.site_mine_point(bare, "SQ|m", [(50.0, 50.0)]) is None)
b, pt = siting.site_wild(geo, "Plains", "SQ|plains", [(50.0, 50.0)], BASE)
check("a base biome is left alone (None: the caller places it as it always did)",
      b == "Plains" and pt is None)
# a shore with no room left: occupied points every 5 units down the whole coast
crowded = [(2.2, float(y)) for y in range(0, 101, 5)]
b, pt = siting.site_wild(geo, "Coastline", "SQ|crowd", crowded, BASE)
check("fallback: a Coastline with no room left on the shore becomes a base biome",
      b in BASE, f"{b} {pt}")
# a river that never enters the county polygon
off_river = siting.CountyGeo(SQ, river_paths=[[(300, 0), (300, 50), (310, 90)]])
b, pt = siting.site_wild(off_river, "Riverbank", "SQ|off", [(50.0, 50.0)], BASE)
check("fallback: a river that never crosses the county gives no Riverbank", b in BASE)

# -- an L-shaped island: concave corners, sea on every side ------------------
L = Polygon([(0, 0), (80, 0), (80, 40), (40, 40), (40, 80), (0, 80)])
SEA_RING = [box(-50, -50, 130, 0), box(80, 0, 130, 40), box(40, 40, 80, 130),
            box(40, 40, 130, 130), box(-50, 80, 40, 130), box(-50, 0, 0, 80)]
isle = siting.CountyGeo(L, sea_polys=SEA_RING, land_polys=[])
isle_pts = []
occ = [(20.0, 20.0)]
for i in range(8):
    b, pt = siting.site_wild(isle, "Beach", f"L|b{i}", occ, BASE)
    if pt is not None and b == "Beach":
        isle_pts.append(pt)
        occ.append(pt)
check("island: Beach points sited round the L's coast", len(isle_pts) >= 5, f"{len(isle_pts)}")
check("island: every one on land, water-inset to 3.9 from the coast, even round the concave corner",
      all(L.contains(Point(p)) and siting.WATER_INSET - EPS <= L.exterior.distance(Point(p)) <= siting.COAST_INSET[1] + 0.2 + EPS
          for p in isle_pts), f"{[round(L.exterior.distance(Point(p)), 2) for p in isle_pts]}")

# -- 10-04 FIX 1: a low shore. export_terrain sinks the land ~1.8 units in on a low
# straight shore; coast points and their children stand clear of that, never in it.
WI = siting.WATER_INSET
check("the water inset clears the ~2.1-unit drowned band measured on three forged worlds",
      WI >= 2.5 and siting.COAST_INSET[0] > WI, f"{WI} {siting.COAST_INSET}")
low_pts = []
occ_low = [(50.0, 50.0)]
for i in range(8):
    for biome in siting.COAST_BIOMES:
        b, pt = siting.site_wild(geo, biome, f"SQ|low{biome}{i}", occ_low, BASE)
        if pt is not None and b == biome:
            low_pts.append(pt)
            occ_low.append(pt)
low_kids = [siting.site_child_point(geo, p, f"SQ|lowkid{i}") for i, p in enumerate(low_pts)]
check("low shore: coast points and their structures stand >= 2.5 from the sea edge (the old 1.5-1.8 drowned)",
      len(low_pts) >= 8 and all(p[0] >= 2.5 for p in low_pts + low_kids),
      f"{len(low_pts)} pts; min x {min(p[0] for p in low_pts + low_kids):.2f}")
check("low shore: the structures of coast points stay on the water-inset side too",
      all(k[0] >= WI - EPS for k in low_kids))

# -- 10-04 FIX 2: a promontory. A county whose land runs out to a narrow tip: the
# base-biome (random) points and every child must stay out of the water's margin too.
TIP_BODY = box(0, 0, 60, 40)
TIP_ARM = box(-30, 18, 0, 22)                      # a 4-wide, 30-long promontory
TIP = unary_union([TIP_BODY, TIP_ARM])
TIP_EAST = box(60, -50, 160, 90)
TIP_SEA = [box(-100, -100, 160, 0), box(-100, 0, 0, 18), box(-100, 18, -30, 22),
           box(-100, 22, 0, 40), box(-100, 40, 60, 90)]
tip_geo = siting.CountyGeo(TIP, sea_polys=TIP_SEA, land_polys=[TIP_EAST])
tip_dry = tip_geo.dry_inner(0.0)
tip_arm_dry = tip_dry.intersection(box(-31, 0, -0.5, 40)).area
check("promontory: the dry ground leaves out the whole narrow arm (4 wide < 2 x the inset)",
      tip_arm_dry < 1e-6, f"{tip_arm_dry}")
tip_wet_oracle = LineString(TIP.exterior.coords).difference(TIP_EAST.buffer(0.05))   # the oracle: edge not shared with land
rnd = random.Random(5)                                     # the probe's own draw: siting itself draws none
tip_samples = []
while len(tip_samples) < 300:
    p = Point(rnd.uniform(-30, 60), rnd.uniform(0, 40))
    if TIP.contains(p) and tip_dry.contains(p):
        tip_samples.append(p)
check("promontory: every point of the dry ground is >= the water inset from the water-facing edges",
      all(tip_geo.is_dry(p) and tip_wet_oracle.distance(p) >= WI - 0.01 for p in tip_samples))
tip_kids = []
tip_pts = []
occ_tip = [(30.0, 20.0)]
for i in range(10):
    for biome in ("Beach", "Cliffs", "Coastline"):
        b, pt = siting.site_wild(tip_geo, biome, f"TIP|{biome}{i}", occ_tip, BASE)
        if pt is not None and b == biome:
            tip_pts.append(pt)
            occ_tip.append(pt)
            tip_kids.append(siting.site_child_point(tip_geo, pt, f"TIP|kid{biome}{i}"))
wet_tip = unary_union(tip_geo.wet)
check("promontory: coast points and their children stay >= the water inset from every sea-facing edge",
      len(tip_pts) >= 4 and all(wet_tip.distance(Point(p)) >= WI - EPS for p in tip_pts + tip_kids),
      f"{len(tip_pts)} pts; min {min(wet_tip.distance(Point(p)) for p in tip_pts + tip_kids):.2f}")
tip_child_bad = []
for p in tip_samples[:60]:
    k = siting.site_child_point(tip_geo, (p.x, p.y), f"TIP|c{p.x:.2f}")
    if not tip_geo.is_dry(Point(k)) and (k[0], k[1]) != (p.x, p.y):
        tip_child_bad.append(k)
check("promontory: a base-biome point's children keep the same margin from the water",
      not tip_child_bad, f"{tip_child_bad[:3]}")

# -- 10-04 FIX 3: a LAKE is water. A lake cell is a Sea component the map generator
# renamed 'Lake'; export_terrain draws neither as land. The county's edge shared with
# no land neighbour is water-facing, so the inset holds against the lake too -- and a
# lake is not a shore, so no coast type is sited on it.
LAKE = box(100, 30, 140, 70)
LAKE_NBRS = [box(100, 0, 200, 30), box(100, 70, 200, 100), SOUTH, MOUNT_N]
RIVER_BY_LAKE = [(96, 5), (96, 50), (96, 95)]               # hugs the lake edge: its east bank is IN the margin
lake_geo = siting.CountyGeo(SQ, sea_polys=[], land_polys=LAKE_NBRS, river_paths=[RIVER_BY_LAKE],
                            mountain_polys=[MOUNT_N])
lake_wet = unary_union(lake_geo.wet)
check("lake: the lake's shore is part of the county's water edge; a border it shares with land is not",
      lake_wet.distance(Point(100, 50)) < 0.2 and lake_wet.distance(Point(50, 0)) > 15
      and lake_wet.distance(Point(100, 20)) > 5, f"{lake_wet.distance(Point(100, 50))}")
check("lake: a lake is water but not a shore (no coast type is sited on it)",
      lake_geo.shore_len == 0
      and all(siting.site_wild(lake_geo, b, f"SQ|lk{b}", [(50.0, 50.0)], BASE)[0] in BASE
              for b in siting.COAST_BIOMES))
lake_edge = LineString([(100, 30), (100, 70)])
lake_pts = []
occ_lake = [(50.0, 50.0)]
for i in range(14):
    for biome in ("Riverbank", "Wetlands", "Foothills"):
        b, pt = siting.site_wild(lake_geo, biome, f"SQ|lake{biome}{i}", occ_lake, BASE)
        if pt is not None and b == biome:
            lake_pts.append(pt)
            occ_lake.append(pt)
lake_kids = [siting.site_child_point(lake_geo, p, f"SQ|lakekid{i}") for i, p in enumerate(lake_pts)]
check("lake: river/mountain points and their children stand >= the water inset from the lake's shore",
      len(lake_pts) >= 6 and all(lake_edge.distance(Point(p)) >= WI - EPS for p in lake_pts + lake_kids),
      f"{len(lake_pts)} pts; min {min(lake_edge.distance(Point(p)) for p in lake_pts + lake_kids):.2f}")
lake_dry = lake_geo.dry_inner(0.0)
check("lake: the dry ground (where base-biome points go) is out of the lake's margin",
      not lake_dry.intersects(box(100 - WI + 0.1, 31, 100, 69)) and lake_dry.contains(Point(90, 50)),
      f"{lake_dry.intersection(box(100 - WI + 0.1, 31, 100, 69)).area}")
mine_lk = siting.site_mine_point(lake_geo, "SQ|lakemine", [(50.0, 50.0)])
check("lake: a mine keeps out of it too", mine_lk is not None and lake_edge.distance(Point(mine_lk)) >= WI - EPS)

# A neighbour's coast: the water touches the NEIGHBOUR, not this county, but comes
# within the inset of this county's ground (a coast running round a neighbour's corner,
# a neighbour thinner than the margin). The water edge is the boundary of all the land.
SLIVER = box(100, 0, 101.5, 100)                 # a 1.5-wide neighbour; open water beyond it
sliver_geo = siting.CountyGeo(SQ, land_polys=[SLIVER, SOUTH, MOUNT_N])
check("neighbour's coast: ground within the inset of water behind a thin neighbour is not dry (the old own-edge rule missed it)",
      not sliver_geo.is_dry(Point(99.2, 50)) and not sliver_geo.dry_inner(0.0).contains(Point(99.2, 50))
      and sliver_geo.dry_inner(0.0).contains(Point(98.5, 50)), f"{sliver_geo.is_dry(Point(99.2, 50))}")
near = siting.land_near(SQ, [("sq", SQ), ("e", SLIVER), ("far", box(500, 500, 520, 520)), ("s", SOUTH)], own_id="sq")
check("land_near: the land polygons within reach of the county, itself and the far ones left out",
      len(near) == 2 and SLIVER in near and SOUTH in near)

# -- 10-04 FIX 4: a town built on a structure's natural spot. Structures and the mine
# are sited before the town exists; the post-pass moves any inside a footprint.
parent_xy = (50.0, 30.0)
natural = siting.site_child_point(geo, parent_xy, "SQ|town|kid")
town_on_it = siting.footprint(natural[0], natural[1], "Settlement",
                              rings=[[(natural[0] - 2, natural[1] - 2), (natural[0] + 2, natural[1] - 2),
                                      (natural[0] + 2, natural[1] + 2), (natural[0] - 2, natural[1] + 2)]])
check("town: the structure's natural spot is inside the footprint (the case to cure)",
      town_on_it.contains(Point(natural)))
moved = siting.resite_child_point(geo, parent_xy, "SQ|town|kid", town_on_it)
d_moved = math.hypot(moved[0] - parent_xy[0], moved[1] - parent_xy[1]) if moved else -1
check("town: it is re-sited beside its parent, clear of the footprint, in the county, in the dry",
      moved is not None and not town_on_it.intersects(Point(moved)) and 0.8 - EPS <= d_moved <= siting.RESITE_WIDER[-1] + EPS
      and geo.dry_inner(siting.LAND_INSET).contains(Point(moved)), f"{moved} d={d_moved}")
check("town: the re-site is deterministic and draws nothing from `random`",
      moved == siting.resite_child_point(geo, parent_xy, "SQ|town|kid", town_on_it))
check("town: a different structure key goes a different way",
      siting.resite_child_point(geo, parent_xy, "SQ|town|kidB", town_on_it) != moved)
deep = siting.footprint(parent_xy[0], parent_xy[1], "Settlement", rings=[[(43, 23), (58, 23), (58, 38), (43, 38)]], margin=0.0)
deep_pt = siting.resite_child_point(geo, parent_xy, "SQ|town|deep", deep)
check("town: a parent deep inside a big footprint (7-8 units of ring each way) is re-sited out of it, wider",
      deep_pt is not None and not deep.intersects(Point(deep_pt))
      and math.hypot(deep_pt[0] - parent_xy[0], deep_pt[1] - parent_xy[1]) > 6.0, f"{deep_pt}")
check("town: a footprint with no way out leaves the structure where it is (None)",
      siting.resite_child_point(geo, parent_xy, "SQ|town|kid", SQ.buffer(5)) is None)
rings_sq = [[(10, 10), (20, 10), (20, 20), (10, 20)]]
fp_t = siting.footprint(15, 15, "Settlement", rings_sq, margin=0.0)
fp_v = siting.footprint(15, 15, "Village", [], margin=0.0)
check("town: the footprint is the rings plus the map's contains-disk (3.2 a town, 2.2 a village, 5.8 a castle)",
      fp_t.contains(Point(19.5, 15)) and not fp_t.contains(Point(21, 15))
      and fp_v.contains(Point(15 + 2.0, 15)) and not fp_v.contains(Point(15 + 2.4, 15))
      and siting.footprint(0, 0, "Fortification", margin=0.0).contains(Point(5.7, 0))
      and not siting.footprint(0, 0, "Fortification", margin=0.0).contains(Point(5.9, 0)))
node_a = {"x": natural[0], "y": natural[1]}
node_b = {"x": 80.0, "y": 20.0}                                  # not in any footprint: stays
mine_node = {"x": 60.0, "y": 90.0}                               # on the mountain side, inside a village footprint
occ_town = [(50.0, 50.0), (60.0, 90.0), (30.0, 5.0)]
village_on_mine = siting.footprint(60.0, 90.0, "Village", margin=siting.TOWN_MARGIN)
n_moved = siting.keep_structs_out_of_towns(
    [(node_a, parent_xy, "SQ|town|kid", geo), (node_b, (80.0, 22.0), "SQ|town|kid2", geo)],
    [town_on_it, village_on_mine])
mine_moved = siting.keep_mine_out_of_towns(geo, [town_on_it, village_on_mine], mine_node, "SQ|town|mine", occ_town)
check("town: the post-pass moves the covered structure and leaves the free one",
      n_moved == 1 and (node_b["x"], node_b["y"]) == (80.0, 20.0)
      and not town_on_it.intersects(Point(node_a["x"], node_a["y"])), f"{n_moved} {node_a}")
check("town: it moves the covered mine, off the footprint, and its entry in the point list follows it",
      mine_moved and not village_on_mine.intersects(Point(mine_node["x"], mine_node["y"]))
      and (mine_node["x"], mine_node["y"]) in occ_town and (60.0, 90.0) not in occ_town,
      f"{mine_moved} {mine_node}")
check("town: the mine stays on the mountain side, inset 2",
      mine_node["y"] >= 78.0 - EPS and dist_to_edge((mine_node["x"], mine_node["y"])) >= 2.0 - EPS)
check("town: a mine clear of the footprints, or with no mine at all, is left alone",
      not siting.keep_mine_out_of_towns(geo, [town_on_it], {"x": 80.0, "y": 90.0}, "SQ|town|mine", list(occ_town))
      and not siting.keep_mine_out_of_towns(geo, [town_on_it], None, "SQ|town|mine", []))
# a footprint reaches over a county border: the neighbour's castle covers this county's structure
castle_next_door = siting.footprint(103.0, 50.0, "Fortification", margin=0.0)      # EAST's keep, 3 units over the border
edge_node = {"x": 98.0, "y": 50.0}                                                  # inside this county, inside that disk
moved_x = siting.keep_structs_out_of_towns([(edge_node, (96.0, 50.0), "SQ|town|edge", geo)], [castle_next_door])
check("town: a neighbouring county's castle disk is cleared too (the post-pass is not a county's own)",
      moved_x == 1 and not castle_next_door.intersects(Point(edge_node["x"], edge_node["y"]))
      and SQ.contains(Point(edge_node["x"], edge_node["y"])), f"{moved_x} {edge_node}")

# -- determinism, and not a draw from `random` -------------------------------
def battery(g):
    out = []
    occ2 = [(50.0, 50.0)]
    for i, biome in enumerate(("Coastline", "Cliffs", "Riverbank", "Wetlands", "Foothills", "Beach")):
        b, pt = siting.site_wild(g, biome, f"SQ|det{i}", occ2, BASE)
        out.append((b, pt))
        if pt is not None:
            occ2.append(pt)
        if pt is not None:
            out.append(siting.site_child_point(g, pt, f"SQ|detkid{i}"))
    out.append(siting.site_mine_point(g, "SQ|detmine", occ2))
    return out


random.seed(1066)
np.random.seed(1066)
py_state, np_state = random.getstate(), np.random.get_state()
first = battery(full_geo())
second = battery(full_geo())
check("determinism: the same inputs give the same points, twice", first == second)
check("no draw from `random` or `np.random`",
      random.getstate() == py_state and np.random.get_state()[1].tolist() == np_state[1].tolist()
      and np.random.get_state()[2] == np_state[2])
check("keys matter: a different slot key gives a different point",
      siting.site_wild(full_geo(), "Beach", "SQ|kA", [], BASE)[1] != siting.site_wild(full_geo(), "Beach", "SQ|kB", [], BASE)[1])
check("unit() stays in [0, 1) and is a pure function of its key",
      all(0.0 <= siting.unit(f"k{i}") < 1.0 for i in range(500)) and siting.unit("a") == siting.unit("a"))
check("the keyed unit is not linear: neighbouring keys do not differ by a fixed mask",
      len({round(siting.unit(f"p{i}|1") - siting.unit(f"p{i}|0"), 6) for i in range(40)}) > 30)
check("county_key uses the name and centre, never an id",
      siting.county_key("Garthaven", 721.355, 391.568) == "Garthaven|721.35|391.57"
      or siting.county_key("Garthaven", 721.355, 391.568) == "Garthaven|721.36|391.57")
_vis_blob = {"hidden_at_forge": False, "worked_at_birth": True}
_hid_blob = {"hidden_at_forge": True, "worked_at_birth": False}
check("sites.is_visible truth table: old-world (unflagged), visible, and hidden (known / worked / neither)",
      sites.is_visible({}, "s1") is True
      and sites.is_visible({"kind": "Quarry"}, "s1") is True
      and sites.is_visible(None, "s1") is True
      and sites.is_visible(_vis_blob, "s1", (), ()) is True
      and sites.is_visible(_vis_blob, "s1", ("other",), ("other",)) is True
      and sites.is_visible(_hid_blob, "s1", (), ()) is False
      and sites.is_visible(_hid_blob, "s1", ("other",), ("other",)) is False
      and sites.is_visible(_hid_blob, "s1", ("s1",), ()) is True
      and sites.is_visible(_hid_blob, "s1", (), ("s1",)) is True
      and sites.is_visible(_hid_blob, "s1", ("s1",), ("s1",)) is True
      and sites.is_visible(json.dumps(_hid_blob), "s1", (), ()) is False
      and sites.is_visible(json.dumps(_hid_blob), "s1", ("s1",), ()) is True)

# -- giant-county spatial spread (bug inbox 20261120-110038) -----------------
# On a 20-county realm every county is giant, so world-relative `area_factor`
# stays ~1.0. `place_siting.spatial_scale` reads `geo.extent / REF_COUNTY_EXTENT`
# so extra towns and villages spread across giant counties while default-sized
# counties stay at scale 1.0.
_norm_sq = box(0, 0, 60, 60)
_norm_geo = siting.CountyGeo(_norm_sq)
_big_sq = box(0, 0, 225, 225)
_big_land = [box(-50, -50, 275, 0), box(-50, 225, 275, 275),
             box(-50, 0, 0, 225), box(225, 0, 275, 225)]
_big_geo = siting.CountyGeo(_big_sq, land_polys=_big_land)
_big_scale = place_siting.spatial_scale(_big_geo, area_factor=1.0)
check("spatial_scale: default-sized county stays 1.0, area_factor still scales, giant extent scales beyond 1.0",
      abs(place_siting.spatial_scale(_norm_geo, 1.0) - 1.0) <= EPS
      and abs(place_siting.spatial_scale(None, 1.0) - 1.0) <= EPS
      and abs(place_siting.spatial_scale(_norm_geo, 4.0) - 2.0) <= EPS
      and abs(_big_scale - (225.0 / place_siting.REF_COUNTY_EXTENT)) <= EPS
      and _big_scale > 2.0,
      f"big_scale={_big_scale:.3f}")

_big_fort = (112.0, 112.0)
_big_seat = (120.0, 112.0)
_big_town_roads = [[(112.0, 10.0), (112.0, 215.0)], [(10.0, 112.0), (215.0, 112.0)]]
_big_extra_pt, _big_extra_kind = place_siting.site_town(
    _big_geo, None, _big_fort, "Giant|town1", _big_town_roads, [],
    [_big_fort, _big_seat], [_big_fort], False,
    settlements=[_big_seat], area_factor=1.0,
)
_big_extra_df = math.hypot(_big_extra_pt[0] - _big_fort[0], _big_extra_pt[1] - _big_fort[1]) if _big_extra_pt else -1.0
_big_extra_ds = math.hypot(_big_extra_pt[0] - _big_seat[0], _big_extra_pt[1] - _big_seat[1]) if _big_extra_pt else -1.0
check("giant county: extra town spreads past unscaled TOWN_RING with scaled settlement spacing even when area_factor=1.0",
      _big_extra_pt is not None
      and place_siting.TOWN_RING[1] < _big_extra_df <= place_siting.TOWN_RING[1] * _big_scale + EPS
      and _big_extra_ds >= place_siting.SETTLEMENT_SPACING * _big_scale - EPS,
      f"pt={_big_extra_pt} kind={_big_extra_kind} d_fort={_big_extra_df:.1f} d_seat={_big_extra_ds:.1f}")

_big_vill_roads = [[(120.0, 10.0), (120.0, 215.0)], [(10.0, 112.0), (215.0, 112.0)]]
_big_vills = place_siting.site_villages(
    _big_geo, None, _big_seat, [_big_fort], "Giant|1", 4,
    _big_vill_roads, [], [_big_fort, _big_seat], area_factor=1.0,
)
_big_vd = [math.hypot(p[0] - _big_seat[0], p[1] - _big_seat[1]) for p, _k in _big_vills]
_big_vsp = [math.hypot(a[0][0] - b[0][0], a[0][1] - b[0][1])
            for i, a in enumerate(_big_vills) for b in _big_vills[i + 1:]]
check("giant county: villages spread past unscaled VILLAGE_RING with scaled pairwise spacing even when area_factor=1.0",
      len(_big_vills) == 4
      and all(place_siting.VILLAGE_RING[1] < d <= place_siting.VILLAGE_RING[1] * _big_scale + EPS for d in _big_vd)
      and bool(_big_vsp) and min(_big_vsp) >= place_siting.VILLAGE_SPACING[0] * _big_scale - EPS,
      f"n={len(_big_vills)} d_town={[round(d, 1) for d in _big_vd]} min_sp={min(_big_vsp) if _big_vsp else 0:.1f}")

_tight_sq = box(0, 0, 36, 12)
_tight_land = [box(-20, -20, 56, 0), box(-20, 12, 56, 32),
               box(-20, 0, 0, 12), box(36, 0, 56, 12)]
_tight_geo = siting.CountyGeo(_tight_sq, land_polys=_tight_land)
_tight_vills = place_siting.site_villages(
    _tight_geo, None, (18.0, 6.0), [(18.0, 6.0)], "Tight|1", 3,
    [], [], [(18.0, 6.0)], area_factor=9.0,
)
_tight_vsp = [math.hypot(a[0][0] - b[0][0], a[0][1] - b[0][1])
              for i, a in enumerate(_tight_vills) for b in _tight_vills[i + 1:]]
check("scaled spacing falls back to unscaled VILLAGE_SPACING in cramped counties (never < 6)",
      len(_tight_vills) == 3 and bool(_tight_vsp)
      and place_siting.VILLAGE_SPACING[-1] - EPS <= min(_tight_vsp) < place_siting.VILLAGE_SPACING[-1] * 3.0,
      f"n={len(_tight_vills)} min_sp={min(_tight_vsp) if _tight_vsp else 0:.1f}")


# ===========================================================================
# B. END TO END -- tiny real worlds
# ===========================================================================
print("--- B. end to end: MapGenerator + the real POIGenerator ---")
from db.map_generator import MapGenerator  # noqa: E402
from db.poi_generator import (  # noqa: E402
    POIGenerator,
    BIOME_LOCATIONS as _BIOME_LOCATIONS,
    CASTLE_ENVELOPE_VERSION,
    SETTLE_MIN,
    SETTLE_MAX,
    VILLAGE_MIN,
    VILLAGE_MAX,
    _wild_water_biome,
)

check("site_rarity water point constants match Phase C3 spec",
      site_rarity.RIVER_POINT_MIN == 1
      and site_rarity.RIVER_POINT_MIN_COUNT == 3
      and site_rarity.RIVER_POINT_SHARE == 0.30
      and site_rarity.COAST_POINT_MIN == 1
      and site_rarity.COAST_POINT_SHARE == 0.25)
check("_wild_water_biome guarantees river (>=3 pts) and coast (>=1 pt) slots and shares further points",
      _wild_water_biome(0, 3, True, False, False, BASE, "SQ|syn") in siting.RIVER_BIOMES
      and _wild_water_biome(0, 2, False, False, True, BASE, "SQ|syn") in siting.COAST_BIOMES
      and _wild_water_biome(0, 3, True, True, True, BASE, "SQ|syn") in siting.RIVER_BIOMES
      and _wild_water_biome(1, 3, True, True, True, BASE, "SQ|syn") in siting.COAST_BIOMES)

# The wilderness biomes. 'Highland Pass' shares the table but is the mountain-pass
# road's own node (its Tollgate is sited by the pass code, not here).
BIOME_LOCATIONS = {k: v for k, v in _BIOME_LOCATIONS.items() if k != "Highland Pass"}

WORLDS = [(11, 40), (7, 60), (23, 100)]
INN = "Traveler's Inn"
TOWN_MAP_RADIUS_RANGE = (5.25, 7.5)
CITY_MAP_RADIUS_MIN = 9.0
MIN_CORR_COUNTIES = 10
MIN_WILD_AREA_RHO = 0.2
MIN_POOLED_MINES = 8
MIN_POOLED_SEATS = 60
CITADEL_SHARE_BAND = (0.04, 0.18)
TOT = {"coast": 0, "river": 0, "mountain": 0, "mine": 0, "vein_mine": 0, "struct": 0, "inn": 0, "wild": 0,
       "wild_road": 0, "water_checked": 0, "town_checked": 0, "lakes": 0, "lake_counties": 0,
       "struct_far": 0}
WRONG = {"coast": [], "river": [], "mountain": [], "mine": [], "vein_mine": [], "struct": [], "inn": [], "road": [],
         "water": [], "town": []}
HILLS_NEAR = []
# Settlement-setting epic (10-04): the castle, the town and the villages are
# SITED (db/place_siting.py) on the exported heightfield, as the forge does it.
from db.export_terrain import export_terrain_data  # noqa: E402
from db import settlement_setting  # noqa: E402
from scipy import ndimage as _ndi  # noqa: E402
import atexit  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

_OWN_WORK = "SOVEREIGN_PROBE_WORK_DIR" not in os.environ
_WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="siting_probe_")
if _OWN_WORK:
    atexit.register(shutil.rmtree, _WORK, True)
PL_TOT = {"fort": 0, "fort_fallback": 0, "town": 0, "town_sep": 0, "town_fallback": 0, "town_far": 0,
          "town_kind": 0, "village": 0, "village_counties": 0, "fort_road_ends": 0,
          "bridge_or_harbour": 0, "seat_direct_checked": 0}
PL_WRONG = {"fort": [], "fort_high": [], "town": [], "village": [], "road_end": [], "centroid_end": [],
            "band": [], "seat_blob": [], "seat_road": [], "citadel_hill": [], "seat_form_unknown": [],
            "county_min": [], "town_radius": []}
SEAT_FORMS = {"joined": 0, "citadel": 0, "separate": 0}
FORT_LOW_PENDING = []   # (CT-12) below-median castles of a level-siting forge, judged once the Terrain exists
WILD_AREA_CORRS = []
ALL_AREA_FACTORS = []
ALL_WILD_COUNTS = []
MINE_ORES = {}
LANDMARK_KINDS = {}
HAS_RIVERS_OR_COAST = False
MIN_HIDDEN_POOL = 10
HIDDEN_SHARE_MIN_BAND = 0.20
HIDDEN_SHARE_SIGMA = 2.5
SITE_TOT = {"econ": 0, "flavour": 0}
SITE_WRONG = {"econ_flags": [], "flavour_flags": [], "vein_overlap": []}
HIDDEN_POOL = {}
C3_TOT = {
    "river_c_ge3": 0,
    "river_c_with_pt": 0,
    "river_c_no_room": 0,
    "coast_c": 0,
    "coast_c_with_pt": 0,
    "coast_c_no_room": 0,
    "fort_env": 0,
}
C3_WRONG = {"river_min": [], "coast_min": [], "fort_env": []}


def _spearman(xs, ys):
    """Order-invariant Spearman rank correlation with midranks for ties."""
    def _ranks(vs):
        idx = sorted(range(len(vs)), key=lambda i: vs[i])
        out = [0.0] * len(vs)
        i = 0
        while i < len(vs):
            j = i + 1
            while j < len(vs) and vs[idx[j]] == vs[idx[i]]:
                j += 1
            avg = 0.5 * (i + j - 1) + 1.0
            for k in range(i, j):
                out[idx[k]] = avg
            i = j
        return out

    if len(xs) < 2 or len(xs) != len(ys):
        return 0.0
    rx, ry = _ranks(xs), _ranks(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx <= 0.0 or dy <= 0.0:
        return 0.0
    return num / (dx * dy)

for seed, n_counties in WORLDS:
    tag = f"seed{seed}/c{n_counties}"
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(width=1600, height=900, num_counties=n_counties,
                          num_duchies=max(2, n_counties // 10), num_kingdoms=1, seed=seed)
        nodes, edges = mg.generate()
        hf = export_terrain_data(mg, nodes, out_dir=os.path.join(_WORK, f"siting_terrain_{seed}"))
        # population_engine names the capitals before the POI pass; without
        # them there is no King's Road, so no county has a road and no inn is
        # ever raised. First county of each duchy is its seat, the first
        # duchy's seat the kingdom's.
        _node = {n["id"]: n for n in nodes}
        _seen_duchy = set()
        for e in edges:
            if e["type"] == "CONTAINS" and _node[e["from"]]["type"] == "Duchy" \
                    and _node[e["to"]]["type"] == "County" and e["from"] not in _seen_duchy:
                _seen_duchy.add(e["from"])
                _node[e["to"]]["is_kingdom_capital" if len(_seen_duchy) == 1 else "is_duchy_capital"] = True
        poi_nodes, poi_edges = POIGenerator(nodes, edges, active_counties=set(), heightfield=hf).generate()

    by = {n["id"]: n for n in nodes}
    for n in poi_nodes:
        by[n["id"]] = n
    polys = {}
    for n in nodes:
        if n.get("polygon"):
            polys[n["id"]] = Polygon(json.loads(n["polygon"])[0])
    land = unary_union([p.buffer(0) for i, p in polys.items() if by[i]["type"] in ("County", "Mountain")])
    land_boundary = land.boundary
    # WATER (10-04): what the terrain draws as land is the County and Mountain
    # polygons and nothing else, so a Sea, a Lake and a gap are all water. (Each
    # grown 0.05 to close hairline gaps between neighbours.)
    land_core = unary_union([p.buffer(0.05) for i, p in polys.items()
                             if by[i]["type"] in ("County", "Mountain")])
    water_edge = land_core.boundary
    rivers = [LineString(json.loads(e["path"])) for e in edges
              if e["type"] == "HAS_RIVER" and e.get("path")]
    river_all = unary_union(rivers) if rivers else None
    counties = {n["id"]: n for n in nodes if n["type"] == "County"}
    if rivers or any(n["type"] == "Sea" for n in nodes):
        HAS_RIVERS_OR_COAST = True

    mtn_of = {}
    river_county_ids = set()
    sea_county_ids = set()
    county_river_paths = {}
    county_sea_polys = {}
    for e in edges:
        if e["type"] == "HAS_RIVER":
            rpath = json.loads(e["path"]) if e.get("path") else None
            for ep in (e["from"], e["to"]):
                if ep in counties:
                    river_county_ids.add(ep)
                    if rpath is not None:
                        county_river_paths.setdefault(ep, []).append(rpath)
        elif e["type"] in ("BORDERS", "CONTAINS"):
            for a, b in ((e["from"], e["to"]), (e["to"], e["from"])):
                if a in counties and by.get(b, {}).get("type") == "Mountain" and b in polys:
                    mtn_of.setdefault(a, {})[b] = polys[b]
                elif e["type"] == "BORDERS" and a in counties and by.get(b, {}).get("type") == "Sea":
                    sea_county_ids.add(a)
                    if b in polys:
                        county_sea_polys.setdefault(a, []).append(polys[b])
    land_items = [(i, p) for i, p in polys.items() if by[i]["type"] in ("County", "Mountain")]

    county_of = {}
    parent_of = {}
    for e in poi_edges:
        if e["type"] == "CONTAINS":
            parent_of[e["to"]] = e["from"]
            if e["from"] in counties:
                county_of[e["to"]] = e["from"]
    # a structure's county is its wilderness parent's county
    for sid, pid in list(parent_of.items()):
        if sid not in county_of and pid in county_of:
            county_of[sid] = county_of[pid]

    # (f8fb447c, PLAN_CT2 X1, 11-18) A FERRY LANDING is not sited by siting.py: poi_generator raises it where a local
    # road meets a river too wide to bridge - a Riverbank point (no blob) of its own ON that river, and the Ferry
    # Crossing structure (blob.crossing.kind == "ferry") on that very point. Its own contract: inside its county, the
    # point on the river (<= FERRY_ON_RIVER from the line, which the crossing is computed on), the structure at its
    # parent's point (d_par == 0).
    FERRY_ON_RIVER = 0.25

    def _is_ferry_struct(n):
        b = n.get("blob")
        return (n["type"] == "Structure" and isinstance(b, dict) and b.get("kind") == "Ferry Crossing"
                and isinstance(b.get("crossing"), dict) and b["crossing"].get("kind") == "ferry")

    _ferry_point_ids = {parent_of.get(n["id"]) for n in poi_nodes if _is_ferry_struct(n)}

    def _is_estate_node(n):
        b = n.get("blob")
        if isinstance(b, dict) and b.get("estate_of"):
            return True
        par = by.get(parent_of.get(n["id"]))
        pb = par.get("blob") if isinstance(par, dict) else None
        return isinstance(pb, dict) and bool(pb.get("estate_of"))

    def band(kind):
        return siting.MOUNTAIN_BAND[kind]

    _dry_cache = {}

    def dry_inner_of(cid):
        """The county shrunk by the mountain inset, less the margin round any water
        near it (the world's water edge: sea, lake, gap) -- the ground "the mountain
        side" is measured on. Stated afresh from the polygons, not from siting."""
        if cid not in _dry_cache:
            poly = polys[cid]
            g = poly.buffer(-siting.MOUNTAIN_INSET)
            near_wet = water_edge.intersection(poly.buffer(siting.WATER_INSET + 1.0))
            if not near_wet.is_empty:
                g = g.difference(near_wet.buffer(siting.WATER_INSET + 0.05))
            _dry_cache[cid] = g
        return _dry_cache[cid]

    vein_mines_in_world = []
    county_ic_mines = set()
    for n in poi_nodes:
        t = n["type"]
        cid = county_of.get(n["id"])
        if cid is None:
            continue
        poly = polys[cid]
        pt = Point(n["x"], n["y"])
        nm = f"{tag} {n['name']}"
        # (E7b) an ESTATE fort's mill (its Riverbank point and Watermill, blob.estate_of: db/estate_mill) is sited on
        # the estate ground's own water by the estate pass, not by siting.py: not on the river line's 1-2.5 band, nor
        # 0.8 from a parent. Its own contract here: inside its county.
        if _is_estate_node(n):
            if not poly.contains(pt):
                WRONG["struct"].append(f"{nm} estate mill outside its county")
            continue
        if t in siting.COAST_BIOMES:
            TOT["coast"] += 1
            d_land = land_boundary.distance(pt)
            ok = poly.contains(pt) and siting.WATER_INSET - EPS <= d_land <= siting.COAST_INSET[1] + 0.2 + EPS
            if not ok:
                WRONG["coast"].append(f"{nm} d_to_coast={d_land:.2f} inside={poly.contains(pt)}")
        elif t in siting.RIVER_BIOMES:
            TOT["river"] += 1
            d_riv = river_all.distance(pt) if river_all is not None else 1e9
            if n["id"] in _ferry_point_ids:
                TOT["ferry_pt"] = TOT.get("ferry_pt", 0) + 1
                if not (poly.contains(pt) and d_riv <= FERRY_ON_RIVER):
                    WRONG["river"].append(f"{nm} ferry landing d_to_river={d_riv:.2f}")
            elif not (poly.contains(pt) and 1.0 <= d_riv <= 2.5):
                WRONG["river"].append(f"{nm} d_to_river={d_riv:.2f}")
        elif t in siting.MOUNTAIN_BIOMES or t == "Mine":
            if t == "Mine":
                _mblob = n.get("blob") if isinstance(n.get("blob"), dict) else {}
                _ore = (_mblob.get("ore") or "").strip()
                if _ore:
                    MINE_ORES[_ore] = MINE_ORES.get(_ore, 0) + 1
                SITE_TOT["econ"] += 1
                _hf = _mblob.get("hidden_at_forge")
                _wb = _mblob.get("worked_at_birth")
                if not (isinstance(_hf, bool) and isinstance(_wb, bool) and _wb == (not _hf)):
                    SITE_WRONG["econ_flags"].append(f"{nm} blob={_mblob}")
                if _ore:
                    _slot = HIDDEN_POOL.setdefault(f"mine:{_ore}", [0, 0])
                    _slot[0] += 1
                    if _hf is True:
                        _slot[1] += 1
                if bool(_mblob.get("vein")):
                    TOT["vein_mine"] += 1
                    vein_mines_in_world.append((cid, n, nm))
                    continue
                if _ore in ("Iron", "Copper"):
                    county_ic_mines.add(cid)
            TOT["mine" if t == "Mine" else "mountain"] += 1
            mt = mtn_of.get(cid)
            if not mt:
                WRONG["mine" if t == "Mine" else "mountain"].append(f"{nm} county has no mountain")
                continue
            m_union = unary_union(list(mt.values()))
            inner = dry_inner_of(cid)
            if inner.is_empty:                  # no dry ground: the point was a fallback
                inner = poly.buffer(-siting.MOUNTAIN_INSET)
            # a mine whose nearest strip was full reaches a step further, up
            # to the widest band of siting.MINE_REACH
            kind = "Mine.widest" if t == "Mine" else t
            reach = inner.distance(m_union) + max(siting._BAND_FLOOR, band(kind) * math.sqrt(poly.area))
            ok = (poly.contains(pt) and poly.exterior.distance(pt) >= siting.MOUNTAIN_INSET - EPS
                  and m_union.distance(pt) <= reach + EPS)
            if not ok:
                WRONG["mine" if t == "Mine" else "mountain"].append(
                    f"{nm} d_to_mtn={m_union.distance(pt):.1f} reach={reach:.1f} edge={poly.exterior.distance(pt):.2f}")
        elif t == "Hills":
            mt = mtn_of.get(cid)
            if mt:
                m_union = unary_union(list(mt.values()))
                inner = dry_inner_of(cid)
                if inner.is_empty:
                    inner = poly.buffer(-siting.MOUNTAIN_INSET)
                reach = inner.distance(m_union) + max(siting._BAND_FLOOR, band("Hills") * math.sqrt(poly.area))
                HILLS_NEAR.append(m_union.distance(pt) <= reach + EPS)
        elif t == "Structure" and parent_of.get(n["id"]) in by and by[parent_of[n["id"]]]["type"] in BIOME_LOCATIONS:
            TOT["struct"] += 1
            _sblob = n.get("blob") if isinstance(n.get("blob"), dict) else {}
            _lkind = (_sblob.get("kind") or "").strip()
            if _lkind:
                LANDMARK_KINDS[_lkind] = LANDMARK_KINDS.get(_lkind, 0) + 1
            if _lkind in sites.ECON_KINDS:
                SITE_TOT["econ"] += 1
                _hf = _sblob.get("hidden_at_forge")
                _wb = _sblob.get("worked_at_birth")
                if not (isinstance(_hf, bool) and isinstance(_wb, bool) and _wb == (not _hf)):
                    SITE_WRONG["econ_flags"].append(f"{nm} blob={_sblob}")
                _slot = HIDDEN_POOL.setdefault(_lkind, [0, 0])
                _slot[0] += 1
                if _hf is True:
                    _slot[1] += 1
            elif "toll" not in _sblob:
                SITE_TOT["flavour"] += 1
                if "hidden_at_forge" in _sblob or "worked_at_birth" in _sblob:
                    SITE_WRONG["flavour_flags"].append(f"{nm} blob={_sblob}")
            par = by[parent_of[n["id"]]]
            c = counties[cid]
            d_par = math.hypot(n["x"] - par["x"], n["y"] - par["y"])
            at_centre = math.hypot(n["x"] - c["x"], n["y"] - c["y"]) < 0.01
            # 0.8-2.0 from its parent -- or, if a town's footprint covered that spot,
            # re-sited by the post-pass: a wider radius (up to RESITE_WIDER[-1])
            TOT["struct_far"] = TOT.get("struct_far", 0) + (1 if d_par > 2.0 + EPS else 0)
            if _is_ferry_struct(n):
                TOT["ferry_struct"] = TOT.get("ferry_struct", 0) + 1
                if not (d_par <= EPS and poly.contains(pt) and not at_centre):
                    WRONG["struct"].append(f"{nm} ferry landing d_par={d_par:.2f} at_centre={at_centre}")
            elif not (0.8 - EPS <= d_par <= siting.RESITE_WIDER[-1] + EPS and poly.contains(pt) and not at_centre):
                WRONG["struct"].append(f"{nm} parent {par['type']} d_par={d_par:.2f} at_centre={at_centre}")
        elif t == INN:
            TOT["inn"] += 1
        if t in BIOME_LOCATIONS:
            TOT["wild"] += 1

    # Inns: every one contained by a County.
    for _vcid, _vn, _vnm in vein_mines_in_world:
        if _vcid in county_ic_mines:
            SITE_WRONG["vein_overlap"].append(_vnm)
    for n in poi_nodes:
        if n["type"] == INN:
            par = parent_of.get(n["id"])
            if par not in counties:
                WRONG["inn"].append(f"{tag} {n['name']} has parent {par}")

    # Wilderness roads end on the wilderness point's FINAL x/y.
    wild_ids = {n["id"]: n for n in poi_nodes if n["type"] in BIOME_LOCATIONS}
    for e in poi_edges:
        if e["type"] == "HAS_ROAD" and e["from"] in wild_ids and e.get("path"):
            w = wild_ids[e["from"]]
            p0 = json.loads(e["path"])[0]
            TOT["wild_road"] += 1
            if math.hypot(p0[0] - w["x"], p0[1] - w["y"]) > 1e-6:
                WRONG["road"].append(f"{tag} {w['name']} road starts {p0} point {w['x']},{w['y']}")

    # Every wilderness point, wilderness structure and mine stands >= WATER_INSET
    # from that water edge (land_core's boundary, above).
    TOT["lakes"] += sum(1 for n in nodes if n["type"] == "Lake")
    lake_ids = {n["id"] for n in nodes if n["type"] == "Lake"}
    TOT["lake_counties"] += len({a for e in edges if e["type"] == "BORDERS"
                                 for a, b in ((e["from"], e["to"]), (e["to"], e["from"]))
                                 if a in counties and b in lake_ids})
    # TOWNS: the county map's footprint of each place (its rings + the contains-disk)
    # in its own county; no wilderness structure or mine inside one.
    feet_of = {}
    for n in poi_nodes:
        cid = county_of.get(n["id"])
        if cid is None or n["type"] not in ("Settlement", "Village"):
            continue
        rings = (n.get("blob") or {}).get("boundary_rings") or []
        feet_of.setdefault(cid, []).append(siting.footprint(n["x"], n["y"], n["type"], rings, margin=0.0))
    # The castle's disk at the castle's OWN spot (settlement-setting epic: it is
    # sited near, no longer on, the county centroid).
    for n in poi_nodes:
        if n["type"] == "Fortification" and county_of.get(n["id"]) in counties:
            feet_of.setdefault(county_of[n["id"]], []).append(
                siting.footprint(n["x"], n["y"], "Fortification", margin=0.0))
    # ANY county's footprint counts: a castle's disk and a town's reach over a border
    all_feet = unary_union([f for fl in feet_of.values() for f in fl])
    for n in poi_nodes:
        t = n["type"]
        cid = county_of.get(n["id"])
        if cid is None or _is_estate_node(n):
            continue
        wild_pt = t in BIOME_LOCATIONS
        wild_struct = (t == "Structure" and parent_of.get(n["id"]) in by
                       and by[parent_of[n["id"]]]["type"] in BIOME_LOCATIONS)
        if not (wild_pt or wild_struct or t == "Mine"):
            continue
        pt = Point(n["x"], n["y"])
        TOT["water_checked"] += 1
        d_w = water_edge.distance(pt)
        if d_w < siting.WATER_INSET - 0.05 - EPS:
            WRONG["water"].append(f"{tag} {n['name']} ({t}) at ({n['x']:.1f},{n['y']:.1f}) {d_w:.2f} from water")
        if wild_struct or t == "Mine":
            TOT["town_checked"] += 1
            if all_feet.contains(pt):
                WRONG["town"].append(f"{tag} {n['name']} ({t}) at ({n['x']:.1f},{n['y']:.1f})")

    # ---- THE CASTLE, THE TOWN, THE VILLAGES (settlement-setting epic) -------
    # Stated afresh from the heightfield and the polygons, not from place_siting.
    hfa = np.asarray(hf, dtype=np.float64)
    H_, W_ = hfa.shape
    d_wat = _ndi.distance_transform_edt(hfa > 0)

    def _dw(x, y):
        return float(d_wat[min(H_ - 1, max(0, int(round(y)))), min(W_ - 1, max(0, int(round(x))))])

    def _h(x, y):
        return float(hfa[min(H_ - 1, max(0, int(round(y)))), min(W_ - 1, max(0, int(round(x))))])

    forts = {county_of[n["id"]]: n for n in poi_nodes
             if n["type"] == "Fortification" and county_of.get(n["id"]) in counties}
    fort_pts = [(f["x"], f["y"]) for f in forts.values()]
    for cid, f in forts.items():
        c = counties[cid]
        poly = polys[cid]
        PL_TOT["fort"] += 1
        d_c = math.hypot(f["x"] - c["x"], f["y"] - c["y"])
        if d_c < 1e-9:
            PL_TOT["fort_fallback"] += 1     # nothing qualified: the centroid
            continue
        fp = Point(f["x"], f["y"])
        if not (d_c <= place_siting.FORT_REACH + EPS and poly.exterior.distance(fp) >= place_siting.FORT_EDGE - EPS
                and _dw(f["x"], f["y"]) >= place_siting.FORT_WATER - EPS):
            PL_WRONG["fort"].append(f"{tag} {f['name']} d_c={d_c:.1f} edge={poly.exterior.distance(fp):.1f} "
                                    f"water={_dw(f['x'], f['y']):.1f}")
        # higher ground than the median of the county's candidate ring (grid 1.0
        # within 15 of the centroid, >= 6 from the edge, >= 6.5 from water)
        inner = poly.buffer(-place_siting.FORT_EDGE).intersection(Point(c["x"], c["y"]).buffer(place_siting.FORT_REACH))
        if not inner.is_empty:
            bx0, by0, bx1, by1 = inner.bounds
            hs = [_h(x, y) for x in np.arange(math.floor(bx0), bx1 + 1) for y in np.arange(math.floor(by0), by1 + 1)
                  if inner.contains(Point(x, y)) and _dw(x, y) >= place_siting.FORT_WATER]
            # (a perfectly flat ring -- a low county the terrain noise never
            # reaches -- has no higher ground to take: the castle ties there)
            flat = len(hs) >= 3 and max(hs) - min(hs) < 0.05
            if len(hs) >= 3 and not flat and not _h(f["x"], f["y"]) > float(np.median(hs)):
                _msg = f"{tag} {f['name']} h={_h(f['x'], f['y']):.2f} median={np.median(hs):.2f}"
                if settlement_setting.CROWN_RULE >= 2:
                    # (CT-12, 11-24) a level-siting forge takes the lower ground
                    # ONLY when no high candidate has level room for its castle
                    # (place_siting.site_fortification). Judged below, once the
                    # probe's Terrain exists: red if a higher point had room.
                    # The forge's HIGH GROUND is its first tier: the top
                    # FORT_HIGH_SHARE by rank AND above the median; the rest
                    # are tried by score, not height, so a higher point outside
                    # that share may fairly lose to a better-scored lower one.
                    _med = float(np.median(hs))
                    _cut = float(np.quantile(hs, 1.0 - place_siting.FORT_HIGH_SHARE))
                    _hi = [(x, y) for x in np.arange(math.floor(bx0), bx1 + 1)
                           for y in np.arange(math.floor(by0), by1 + 1)
                           if inner.contains(Point(x, y)) and _dw(x, y) >= place_siting.FORT_WATER
                           and _h(x, y) > _med and _h(x, y) >= _cut]
                    FORT_LOW_PENDING.append((_msg, _hi))
                else:
                    PL_WRONG["fort_high"].append(_msg)
    # Every road with a castle end ENDS on the castle; none ends on an empty centroid.
    occupied_xy = np.array([(n["x"], n["y"]) for n in poi_nodes])
    for e in poi_edges:
        if e["type"] != "HAS_ROAD" or not e.get("path"):
            continue
        p = json.loads(e["path"])
        for nid, pt in ((e["from"], p[0]), (e["to"], p[-1])):
            if by.get(nid, {}).get("type") == "Fortification":
                PL_TOT["fort_road_ends"] += 1
                if math.hypot(pt[0] - by[nid]["x"], pt[1] - by[nid]["y"]) > 1e-6:
                    PL_WRONG["road_end"].append(f"{tag} {by[nid]['name']} road ends at {pt}")
            for c in counties.values():
                if math.hypot(pt[0] - c["x"], pt[1] - c["y"]) < 0.5 and \
                        np.hypot(occupied_xy[:, 0] - c["x"], occupied_xy[:, 1] - c["y"]).min() > 0.5:
                    PL_WRONG["centroid_end"].append(f"{tag} road end on {c['name']}'s empty centroid")
    # Towns and villages (Package P1): seat towns take one of three forms
    # ('joined' at SEAT_JOINED_DIST of map_radius, 'citadel' at SEAT_CITADEL_DIST
    # on hill ground, or 'separate' in site_town's area-widened ladder); non-seat
    # towns use site_town's ladder; villages stand in VILLAGE_RING (outer ring
    # widened by place_siting.spatial_scale) up to VILLAGE_MAX per county; every place
    # either ON the water (<= 3) or clearly inland (>= 6.5).
    county_areas = {cid: (float(siting._one_polygon(polys[cid]).area) if cid in polys else 0.0)
                    for cid in sorted(counties)}
    sorted_areas = sorted(a for a in county_areas.values() if a > 0.0)
    if not sorted_areas:
        median_area = 1.0
    elif len(sorted_areas) % 2 == 1:
        median_area = sorted_areas[len(sorted_areas) // 2]
    else:
        mid_i = len(sorted_areas) // 2
        median_area = 0.5 * (sorted_areas[mid_i - 1] + sorted_areas[mid_i])
    terrain_probe = settlement_setting.Terrain(
        hf, lake_polys=[polys[n["id"]] for n in nodes if n["type"] == "Lake" and n["id"] in polys]
    )
    # (CT-12) the castles a level-siting forge put below their county's median:
    # wrong only if some higher point of the ring had level room after all.
    _mtns = unary_union([polys[n["id"]] for n in nodes if n["type"] == "Mountain" and n["id"] in polys]) or None
    for _msg, _hi in FORT_LOW_PENDING:
        _roomy = next(((x, y) for x, y in _hi
                       if place_siting.fort_level_room(terrain_probe, x, y, _mtns)), None)
        if _roomy is not None:
            PL_WRONG["fort_high"].append(f"{_msg} (higher ({_roomy[0]:.0f},{_roomy[1]:.0f}) had level room)")
    FORT_LOW_PENDING.clear()
    if vein_mines_in_world:
        keepout_parts = []
        for _n in poi_nodes:
            _cid = county_of.get(_n["id"])
            if _cid not in counties:
                continue
            if _n["type"] in ("Settlement", "Village"):
                _rings = (_n.get("blob") or {}).get("boundary_rings") or []
                keepout_parts.append(siting.footprint(_n["x"], _n["y"], _n["type"], _rings))
            elif _n["type"] == "Fortification":
                keepout_parts.append(siting.footprint(_n["x"], _n["y"], "Fortification"))
        all_feet_keepout = unary_union(keepout_parts) if keepout_parts else None
        for v_cid, v_n, v_nm in vein_mines_in_world:
            v_poly = polys[v_cid]
            v_pt = Point(v_n["x"], v_n["y"])
            v_edge = v_poly.exterior.distance(v_pt)
            inset_ok = v_poly.contains(v_pt) and v_edge >= siting.MOUNTAIN_INSET - EPS
            on_hill = place_siting.has_hill_ground(terrain_probe, (v_n["x"], v_n["y"]), has_mountain=False)
            ground_ok = on_hill
            if not ground_ok:
                cz = dry_inner_of(v_cid).buffer(-0.05)
                if cz.is_empty:
                    cz = dry_inner_of(v_cid)
                if cz.is_empty:
                    cz = v_poly.buffer(-siting.MOUNTAIN_INSET)
                cz_clear = cz.difference(all_feet_keepout) if all_feet_keepout is not None else cz
                if cz_clear.is_empty or cz_clear.area < 0.5:
                    cz_clear = cz.difference(all_feet)
                if cz_clear.is_empty:
                    cz_clear = cz
                gxs, gys = place_siting._grid(cz_clear, 3.0)
                if len(gxs) < 16:
                    gxs, gys = place_siting._grid(cz_clear, place_siting.STEP)
                if len(gxs) > 0:
                    lok = terrain_probe.is_land(gxs, gys)
                    if lok.any():
                        gxs, gys = gxs[lok], gys[lok]
                    off_c = np.hypot(gxs - counties[v_cid]["x"], gys - counties[v_cid]["y"]) >= 0.6
                    if off_c.any():
                        gxs, gys = gxs[off_c], gys[off_c]
                if len(gxs) == 0:
                    ground_ok = True
                else:
                    any_hill = any(
                        place_siting.has_hill_ground(terrain_probe, (float(gx), float(gy)), has_mountain=False)
                        for gx, gy in zip(gxs, gys)
                    )
                    if not any_hill:
                        ghs = terrain_probe.px_heights(gxs, gys)
                        ground_ok = (
                            float(ghs.max() - ghs.min()) < 0.05
                            or _h(v_n["x"], v_n["y"]) >= float(np.percentile(ghs, 80)) - EPS
                        )
            if not (inset_ok and ground_ok):
                WRONG["vein_mine"].append(
                    f"{v_nm} on_hill={on_hill} ground_ok={ground_ok} edge={v_edge:.2f}"
                )
    fort_fp_by_cid = {cid: siting.footprint(f["x"], f["y"], "Fortification", margin=0.0)
                      for cid, f in forts.items()}
    road_pairs = {(e["from"], e["to"]) for e in poi_edges if e["type"] == "HAS_ROAD"}

    places_by_c = {}
    for n in poi_nodes:
        if n["type"] in ("Settlement", "Village") and county_of.get(n["id"]) in counties:
            places_by_c.setdefault(county_of[n["id"]], []).append(n)
            dw = _dw(n["x"], n["y"])
            if 3.0 < dw < place_siting.INLAND_MIN - EPS and (n["blob"].get("setting") or {}).get("site") != "fallback":
                PL_WRONG["band"].append(f"{tag} {n['name']} {dw:.1f} from the water")

    for cid in sorted(counties):
        pl = places_by_c.get(cid, [])
        f = forts.get(cid)
        towns = [n for n in pl if n["type"] == "Settlement"]
        vills = [n for n in pl if n["type"] == "Village"]
        if len(towns) < SETTLE_MIN or len(vills) < VILLAGE_MIN:
            PL_WRONG["county_min"].append(
                f"{tag} {counties[cid]['name']} settlements={len(towns)} villages={len(vills)}"
            )
        if f is None or not towns:
            PL_WRONG["seat_blob"].append(
                f"{tag} {counties[cid]['name']} fort={f is not None} settlements={len(towns)}"
            )
            continue

        c_area = county_areas.get(cid, 0.0)
        area_factor = (c_area / median_area) if (c_area > 0.0 and median_area > 0.0) else 1.0
        c_geo_scale = siting.CountyGeo(polys[cid]) if cid in polys else None
        ring_scale = place_siting.spatial_scale(c_geo_scale, area_factor)

        seat_towns = [n for n in towns if bool((n.get("blob") or {}).get("seat"))]
        if len(seat_towns) != 1:
            PL_WRONG["seat_blob"].append(f"{tag} {counties[cid]['name']} seat_count={len(seat_towns)}")
        seat_town = seat_towns[0] if seat_towns else towns[0]
        s_blob = seat_town.get("blob") or {}
        f_blob = f.get("blob") or {}
        s_form = s_blob.get("seat_form")
        f_form = f_blob.get("seat_form")
        s_dist = s_blob.get("seat_dist")
        f_dist = f_blob.get("seat_dist")
        exp_dist = round(float(math.hypot(seat_town["x"] - f["x"], seat_town["y"] - f["y"])), 2)
        if not (
            s_form in ("joined", "citadel", "separate")
            and s_form == f_form
            and s_dist is not None
            and f_dist is not None
            and s_dist == f_dist
            and abs(float(s_dist) - exp_dist) <= EPS
            and s_blob.get("seat_fort_id") == f["id"]
            and f_blob.get("seat_town_id") == seat_town["id"]
        ):
            PL_WRONG["seat_blob"].append(
                f"{tag} {seat_town['name']} s=({s_form},{s_dist},{s_blob.get('seat_fort_id')}) "
                f"f=({f_form},{f_dist},{f_blob.get('seat_town_id')}) exp_dist={exp_dist}"
            )
        if s_form in SEAT_FORMS:
            SEAT_FORMS[s_form] += 1
        else:
            PL_WRONG["seat_form_unknown"].append(f"{tag} {seat_town['name']} form={s_form!r}")
        if s_form == "citadel":
            if not place_siting.has_hill_ground(terrain_probe, (f["x"], f["y"]),
                                                has_mountain=bool(cid in mtn_of)):
                PL_WRONG["citadel_hill"].append(f"{tag} {seat_town['name']} citadel without hill ground")
        if s_form in ("joined", "citadel"):
            PL_TOT["seat_direct_checked"] += 1
            if not ((seat_town["id"], f["id"]) in road_pairs and (f["id"], seat_town["id"]) in road_pairs):
                PL_WRONG["seat_road"].append(f"{tag} {seat_town['name']} <-> {f['name']} ({s_form})")

        for t in towns:
            t_blob = t.get("blob") or {}
            t_kind = t_blob.get("kind")
            mr_st = (t_blob.get("setting") or {}).get("map_radius")
            if t_kind == "Town":
                PL_TOT["town_kind"] += 1
                if (
                    mr_st is None
                    or float(mr_st) >= CITY_MAP_RADIUS_MIN - EPS
                    or not (TOWN_MAP_RADIUS_RANGE[0] - EPS <= float(mr_st) <= TOWN_MAP_RADIUS_RANGE[1] + EPS)
                ):
                    PL_WRONG["town_radius"].append(f"{tag} {t['name']} map_radius={mr_st}")
            is_seat = t is seat_town
            site = (t_blob.get("setting") or {}).get("site")
            PL_TOT["town"] += 1
            PL_TOT["bridge_or_harbour"] += site in ("bridge", "harbour", "junction")
            if site == "fallback":
                PL_TOT["town_fallback"] += 1
                continue
            pt_t = Point(t["x"], t["y"])
            d_f = math.hypot(t["x"] - f["x"], t["y"] - f["y"])
            other_fort_dists = [math.hypot(t["x"] - of["x"], t["y"] - of["y"])
                                for ocid, of in forts.items() if ocid != cid]
            near_other_fort = min(other_fort_dists) if other_fort_dists else float("inf")
            on_other_fort = any(fp.contains(pt_t) for ocid, fp in fort_fp_by_cid.items() if ocid != cid)
            if on_other_fort or near_other_fort < 6.0 - EPS:
                PL_WRONG["town"].append(
                    f"{tag} {t['name']} other_fort={near_other_fort:.1f} on_other_fp={on_other_fort}"
                )
            if is_seat and s_form in ("joined", "citadel"):
                rad_mult = 2.0 if t_kind == "City" else 1.0
                mr = float(settlement_setting.map_radius("Settlement", rad_mult, t["x"], t["y"]))
                lo, hi = (place_siting.SEAT_JOINED_DIST if s_form == "joined"
                          else place_siting.SEAT_CITADEL_DIST)
                ratio = (d_f / mr) if mr > 0.0 else -1.0
                if not (mr > 0.0 and lo - EPS <= ratio <= hi + EPS):
                    PL_WRONG["town"].append(
                        f"{tag} {t['name']} {s_form} d_fort={d_f:.2f} mr={mr:.2f} ratio={ratio:.3f}"
                    )
            else:
                near_fort = min(math.hypot(t["x"] - x, t["y"] - y) for x, y in fort_pts)
                on_own_fort = cid in fort_fp_by_cid and fort_fp_by_cid[cid].contains(pt_t)
                # the ladder: 9.5-25*ring_scale, then 9.5-35*ring_scale, then 6-60*ring_scale
                if not (6.0 - EPS <= d_f <= 60.0 * ring_scale + EPS
                        and near_fort >= 6.0 - EPS and not on_own_fort):
                    PL_WRONG["town"].append(
                        f"{tag} {t['name']} d_fort={d_f:.1f} max={60.0 * ring_scale:.1f} "
                        f"nearest_fort={near_fort:.1f} on_own_fp={on_own_fort}"
                    )
                PL_TOT["town_sep"] += 1
                PL_TOT["town_far"] += (
                    not (place_siting.TOWN_RING[0] - EPS <= d_f
                         <= place_siting.TOWN_RING[1] * ring_scale + EPS)
                )
            if site == "harbour" and _dw(t["x"], t["y"]) > place_siting.SHORE_MAX + EPS:
                PL_WRONG["town"].append(f"{tag} {t['name']} 'harbour' {_dw(t['x'], t['y']):.1f} from water")

        if vills:
            PL_TOT["village_counties"] += 1
        if len(vills) > VILLAGE_MAX:
            PL_WRONG["village"].append(f"{tag} {len(vills)} villages in one county (max {VILLAGE_MAX})")
        for v in vills:
            PL_TOT["village"] += 1
            d_t = math.hypot(v["x"] - seat_town["x"], v["y"] - seat_town["y"])
            others = [math.hypot(v["x"] - o["x"], v["y"] - o["y"]) for o in vills if o is not v]
            near_fort = min(math.hypot(v["x"] - x, v["y"] - y) for x, y in fort_pts)
            if (v["blob"].get("setting") or {}).get("site") == "fallback":
                continue
            v_ring_hi = place_siting.VILLAGE_RING[1] * ring_scale
            on_any_fort = any(fp.contains(Point(v["x"], v["y"])) for fp in fort_fp_by_cid.values())
            if not (place_siting.VILLAGE_RING[0] - EPS <= d_t <= v_ring_hi + EPS
                    and (not others or min(others) >= place_siting.VILLAGE_SPACING[-1] - EPS)
                    and near_fort >= place_siting.VILLAGE_FORT_CLEAR - EPS
                    and not on_any_fort):
                PL_WRONG["village"].append(
                    f"{tag} {v['name']} d_town={d_t:.1f} ring_hi={v_ring_hi:.1f} "
                    f"spacing={(min(others) if others else 0):.1f} fort={near_fort:.1f}"
                )

    wild_by_c = {}
    wild_nodes_by_c = {}
    for n in poi_nodes:
        if n["type"] in BIOME_LOCATIONS and county_of.get(n["id"]) in counties and not _is_estate_node(n):
            wild_by_c[county_of[n["id"]]] = wild_by_c.get(county_of[n["id"]], 0) + 1
            wild_nodes_by_c.setdefault(county_of[n["id"]], []).append(n)

    for fn in poi_nodes:
        if fn["type"] != "Fortification":
            continue
        C3_TOT["fort_env"] += 1
        fcid = county_of.get(fn["id"])
        c_node = counties.get(fcid)
        c_wealth = (c_node.get("blob") or {}).get("wealth") if c_node is not None else None
        f_env = (fn.get("blob") or {}).get("envelope")
        env_w = f_env.get("county_wealth") if isinstance(f_env, dict) else None
        env_v = f_env.get("v") if isinstance(f_env, dict) else None
        if not (
            c_node is not None
            and isinstance(c_wealth, (int, float))
            and not isinstance(c_wealth, bool)
            and isinstance(f_env, dict)
            and env_v == CASTLE_ENVELOPE_VERSION
            and isinstance(env_w, (int, float))
            and not isinstance(env_w, bool)
            and env_w == c_wealth
        ):
            C3_WRONG["fort_env"].append(
                f"{tag} {fn.get('name', fn['id'])} env={f_env!r} county_wealth={c_wealth!r}"
            )

    cids_sorted = sorted(counties)
    for cid in cids_sorted:
        c_wild_nodes = wild_nodes_by_c.get(cid, [])
        if (cid in river_county_ids or cid in sea_county_ids) and cid in polys:
            c_geo = siting.CountyGeo(
                polys[cid],
                sea_polys=county_sea_polys.get(cid, ()),
                land_polys=siting.land_near(polys[cid], land_items, own_id=cid),
                river_paths=county_river_paths.get(cid, ()),
                mountain_polys=list(mtn_of.get(cid, {}).values()),
            )
            f_c = forts.get(cid)
            pl_c = places_by_c.get(cid, [])
            pre_wild_occ = ([(f_c["x"], f_c["y"])] if f_c is not None else []) + [
                (p["x"], p["y"]) for p in pl_c
            ]
            ckey = siting.county_key(counties[cid]["name"], counties[cid]["x"], counties[cid]["y"])
            has_riv_slot = cid in river_county_ids and len(c_wild_nodes) >= site_rarity.RIVER_POINT_MIN_COUNT
            if has_riv_slot:
                C3_TOT["river_c_ge3"] += 1
                if any(w["type"] in siting.RIVER_BIOMES for w in c_wild_nodes):
                    C3_TOT["river_c_with_pt"] += 1
                else:
                    riv_room = bool(c_geo.river_segs) and all(
                        siting.site_river_point(c_geo, f"probe_riv|{ckey}|{k}", pre_wild_occ) is not None
                        for k in range(3)
                    )
                    if not riv_room:
                        C3_TOT["river_c_no_room"] += 1
                    else:
                        C3_WRONG["river_min"].append(
                            f"{tag} {counties[cid]['name']} wild={len(c_wild_nodes)} river_len={c_geo.river_len:.1f}"
                        )
            if cid in sea_county_ids:
                C3_TOT["coast_c"] += 1
                if any(w["type"] in siting.COAST_BIOMES for w in c_wild_nodes):
                    C3_TOT["coast_c_with_pt"] += 1
                else:
                    occ_at_coast = pre_wild_occ + (
                        [(c_wild_nodes[0]["x"], c_wild_nodes[0]["y"])]
                        if (has_riv_slot and c_wild_nodes)
                        else []
                    )
                    cst_room = (c_geo.shore_len >= siting.SHORE_MIN) and all(
                        siting.site_coast_point(c_geo, f"probe_cst|{ckey}|{k}|{b}", occ_at_coast, b) is not None
                        for k in range(2)
                        for b in siting.COAST_BIOMES
                    )
                    if not cst_room:
                        C3_TOT["coast_c_no_room"] += 1
                    else:
                        C3_WRONG["coast_min"].append(
                            f"{tag} {counties[cid]['name']} wild={len(c_wild_nodes)} shore_len={c_geo.shore_len:.1f}"
                        )
    for cid in cids_sorted:
        c_area = county_areas.get(cid, 0.0)
        af = (c_area / median_area) if (c_area > 0.0 and median_area > 0.0) else 1.0
        ALL_AREA_FACTORS.append(af)
        ALL_WILD_COUNTS.append(wild_by_c.get(cid, 0))
    if len(cids_sorted) < MIN_CORR_COUNTIES:
        print(f"  note: {tag} has {len(cids_sorted)} counties (< {MIN_CORR_COUNTIES}); "
              f"omitting per-world area-wilderness rank correlation")
    else:
        WILD_AREA_CORRS.append((
            tag,
            _spearman([county_areas[cid] for cid in cids_sorted],
                      [wild_by_c.get(cid, 0) for cid in cids_sorted]),
        ))

    print(f"  {tag}: counties={len(counties)} wild={sum(1 for n in poi_nodes if n['type'] in BIOME_LOCATIONS)} "
          f"coast={sum(1 for n in poi_nodes if n['type'] in siting.COAST_BIOMES)} "
          f"river={sum(1 for n in poi_nodes if n['type'] in siting.RIVER_BIOMES)} "
          f"mountain={sum(1 for n in poi_nodes if n['type'] in siting.MOUNTAIN_BIOMES)} "
          f"mines={sum(1 for n in poi_nodes if n['type'] == 'Mine')} "
          f"inns={sum(1 for n in poi_nodes if n['type'] == INN)}")

print(f"  totals: {TOT}")
check("e2e: coast-type points exist to test", TOT["coast"] > 10, f"{TOT['coast']}")
check("e2e: every Coastline/Beach/Cliffs point is on the coast, on land (1.5-3.2 in)",
      not WRONG["coast"], "; ".join(WRONG["coast"][:4]))
check("e2e: every Riverbank/Wetlands point is 1-2.5 from a river and not on it",
      not WRONG["river"], "; ".join(WRONG["river"][:4]))
check("e2e: every Foothills/Mountainside point is on its county's mountain side, inset >= 2",
      not WRONG["mountain"], "; ".join(WRONG["mountain"][:4]))
# A mine in a county with no room left on its mountain side (a ~25-unit county
# already holding seven points at the 6-unit spacing) falls back to a random
# point, as before: 1 mine in ~400 across 30 worlds. A siting BUG moves them all.
check("e2e: the mines are on their counties' mountain sides (vein mines on hill ground or top-20% highest ground when a county has no hill cells), inset >= 2 (a full tiny county may fall back)",
      TOT["mine"] > 10 and len(WRONG["mine"]) <= max(1, 0.05 * TOT["mine"]) and not WRONG["vein_mine"],
      f"{len(WRONG['mine'])} of {TOT['mine']} mines off ({'; '.join(WRONG['mine'][:3])}); "
      f"{len(WRONG['vein_mine'])} of {TOT['vein_mine']} veins off ({'; '.join(WRONG['vein_mine'][:3])})")
check("e2e: Hills in a mountain county take its mountain side (>= 80%; a full side falls back)",
      (sum(HILLS_NEAR) >= 0.8 * len(HILLS_NEAR)) if HILLS_NEAR else True,
      f"{HILLS_NEAR.count(False)} of {len(HILLS_NEAR)} off")
# The last resort for a structure in a squeeze (a strip too thin for any offset
# at all) is its parent's own point: 2 in ~10,700 across 36 worlds before the
# retry radii went in. A siting BUG would move them all, so a 0.2% allowance.
check("e2e: structures stand 0.8-2.0 from their parent (a town-covered one re-sited up to 9), in their county, never on its centre",
      TOT["struct"] > 20 and len(WRONG["struct"]) <= max(1, 0.002 * TOT["struct"]),
      f"{len(WRONG['struct'])} of {TOT['struct']} off: " + "; ".join(WRONG["struct"][:4]))
check("e2e: only the few structures a town covered stand beyond 2.0 from their parent (<= 8%)",
      TOT.get("struct_far", 0) <= 0.08 * TOT["struct"], f"{TOT.get('struct_far', 0)} of {TOT['struct']}")
check("e2e: every Traveler's Inn is contained by a County",
      TOT["inn"] > 0 and not WRONG["inn"], f"{TOT['inn']} inns; " + "; ".join(WRONG["inn"][:4]))
check("e2e: wilderness roads begin on the wilderness point's final x/y",
      TOT["wild_road"] > 10 and not WRONG["road"], f"{TOT['wild_road']} {'; '.join(WRONG['road'][:4])}")
print(f"  lakes in the worlds: {TOT['lakes']} ({TOT['lake_counties']} counties border one); "
      f"water-checked {TOT['water_checked']}, town-checked {TOT['town_checked']}")
check("e2e: no wilderness point, structure or mine stands within the water inset of a sea, lake or gap edge",
      TOT["water_checked"] > 100 and not WRONG["water"],
      f"{len(WRONG['water'])} of {TOT['water_checked']}: " + "; ".join(WRONG["water"][:4]))
# Without the post-pass ~1 in 600 structures stands in a footprint; with it the
# one that can stay is a parent deep inside a footprint with no room round it (a
# village over a county border, 1 in ~600 in 600 forged tries). A BUG moves them all.
check("e2e: no wilderness structure or mine stands inside a town's, village's or castle's footprint (one parent with no room may stay)",
      TOT["town_checked"] > 20 and len(WRONG["town"]) <= 1,
      f"{len(WRONG['town'])} of {TOT['town_checked']}: " + "; ".join(WRONG["town"][:4]))

print(f"  places: {PL_TOT}; seat_forms={SEAT_FORMS}; wild_area_corrs={[(t, round(r, 3)) for t, r in WILD_AREA_CORRS]}")
check("e2e: castles exist to test, and few fall back to the centroid (nothing qualified)",
      PL_TOT["fort"] > 100 and PL_TOT["fort_fallback"] <= 0.05 * PL_TOT["fort"],
      f"{PL_TOT['fort_fallback']} of {PL_TOT['fort']}")
check("e2e: every sited castle is within 15 of its centroid, >= 6 from its county's edge and >= 6.5 from water",
      not PL_WRONG["fort"], f"{len(PL_WRONG['fort'])}: " + "; ".join(PL_WRONG["fort"][:4]))
check("e2e: every sited castle stands higher than the median of its county's candidate ring (a level-siting forge, "
      "CROWN_RULE >= 2: or no higher point of the ring has level room for its castle)",
      not PL_WRONG["fort_high"], f"{len(PL_WRONG['fort_high'])}: " + "; ".join(PL_WRONG["fort_high"][:4]))
check("e2e: every road with a castle end ends ON the castle, and none on an empty county centroid",
      PL_TOT["fort_road_ends"] > 50 and not PL_WRONG["road_end"] and not PL_WRONG["centroid_end"],
      "; ".join((PL_WRONG["road_end"] + PL_WRONG["centroid_end"])[:4]))
check("e2e: every separate/non-seat town stands in the castle distance ladder (>= 90% in the primary ring), joined seats at SEAT_JOINED_DIST and citadel seats at SEAT_CITADEL_DIST of map_radius, never on another castle; a 'harbour' is on the water",
      PL_TOT["town"] > 100 and PL_TOT["town_sep"] > 50 and not PL_WRONG["town"]
      and PL_TOT["town_far"] <= 0.1 * PL_TOT["town_sep"],
      f"far={PL_TOT['town_far']}/{PL_TOT['town_sep']} " + "; ".join(PL_WRONG["town"][:4]))
check("e2e: some towns are bridge / harbour / junction towns",
      PL_TOT["bridge_or_harbour"] > 0, f"{PL_TOT['bridge_or_harbour']}")
check(f"e2e: every village stands {place_siting.VILLAGE_RING[0]:g}-{place_siting.VILLAGE_RING[1]:g}*spatial_scale from its town, >= {place_siting.VILLAGE_SPACING[-1]:g} from the next (scaled -> 12 -> 9 -> 6), >= {place_siting.VILLAGE_FORT_CLEAR:g} from every castle, <= {VILLAGE_MAX} a county",
      PL_TOT["village"] > 100 and not PL_WRONG["village"],
      f"{len(PL_WRONG['village'])}: " + "; ".join(PL_WRONG["village"][:4]))
check("e2e: no town or village stands in the coast band (3 < water < 6.5): on the water or clearly inland",
      not PL_WRONG["band"], f"{len(PL_WRONG['band'])}: " + "; ".join(PL_WRONG["band"][:4]))

_n_seats = sum(SEAT_FORMS.values())
_s_joined = (SEAT_FORMS["joined"] / _n_seats) if _n_seats else 0.0
_s_citadel = (SEAT_FORMS["citadel"] / _n_seats) if _n_seats else 0.0
_s_separate = (SEAT_FORMS["separate"] / _n_seats) if _n_seats else 0.0
_joined_lo = place_siting.SEAT_JOINED - 0.20
_joined_hi = place_siting.SEAT_JOINED_CITY + place_siting.SEAT_CITADEL
_citadel_lo = 0.15 * place_siting.SEAT_CITADEL
_citadel_hi = 2.2 * place_siting.SEAT_CITADEL
_sep_lo = 1.0 - place_siting.SEAT_JOINED_CITY - place_siting.SEAT_CITADEL - 0.10
_sep_hi = 1.0 - place_siting.SEAT_JOINED - place_siting.SEAT_CITADEL + 0.25
check("e2e: seat_form shares lie within a loose band of the constants, and citadel seats stand only on hill ground",
      _n_seats > 100
      and not PL_WRONG["seat_form_unknown"]
      and not PL_WRONG["citadel_hill"]
      and (_joined_lo <= _s_joined <= _joined_hi)
      and (_citadel_lo <= _s_citadel <= _citadel_hi)
      and (_sep_lo <= _s_separate <= _sep_hi),
      f"forms={SEAT_FORMS} shares=({_s_joined:.2f},{_s_citadel:.2f},{_s_separate:.2f}) "
      f"hill_err={PL_WRONG['citadel_hill'][:3]}")
check("e2e: seat_form and seat_dist are stored on both the seat Settlement and the Fortification and agree",
      _n_seats > 100 and not PL_WRONG["seat_blob"],
      f"{len(PL_WRONG['seat_blob'])}: " + "; ".join(PL_WRONG["seat_blob"][:4]))
check("e2e: a direct HAS_ROAD joins every joined or citadel seat town to its castle",
      PL_TOT["seat_direct_checked"] > 20 and not PL_WRONG["seat_road"],
      f"checked={PL_TOT['seat_direct_checked']} err=" + "; ".join(PL_WRONG["seat_road"][:4]))
if len(ALL_AREA_FACTORS) < MIN_CORR_COUNTIES and not WILD_AREA_CORRS:
    print(f"  note: total counties ({len(ALL_AREA_FACTORS)}) < {MIN_CORR_COUNTIES}; "
          f"omitting area-wilderness rank correlation assertion")
else:
    _pooled_rho = _spearman(ALL_AREA_FACTORS, ALL_WILD_COUNTS)
    check("e2e: wilderness point count per county rises with county area (positive rank correlation)",
          bool(WILD_AREA_CORRS)
          and all(r > MIN_WILD_AREA_RHO for _t, r in WILD_AREA_CORRS)
          and _pooled_rho > MIN_WILD_AREA_RHO,
          f"per_world={[(t, round(r, 3)) for t, r in WILD_AREA_CORRS]} pooled={_pooled_rho:.3f}")
check(f"e2e: every county still has at least {SETTLE_MIN} settlement and {VILLAGE_MIN} village",
      PL_TOT["fort"] > 100 and not PL_WRONG["county_min"],
      f"{len(PL_WRONG['county_min'])}: " + "; ".join(PL_WRONG["county_min"][:4]))
check("e2e: no Town has a city-sized map radius (every Town is in 5.25-7.5)",
      PL_TOT["town_kind"] > 50 and not PL_WRONG["town_radius"],
      f"checked={PL_TOT['town_kind']} err=" + "; ".join(PL_WRONG["town_radius"][:4]))

_top_landmarks = sorted(LANDMARK_KINDS.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
print(f"  rarity: mine_ores={dict(sorted(MINE_ORES.items()))}; top_landmarks={_top_landmarks}")
_n_pooled_mines = sum(MINE_ORES.values())
if _n_pooled_mines < MIN_POOLED_MINES:
    print(f"  note: pooled mines ({_n_pooled_mines}) < {MIN_POOLED_MINES}; "
          f"omitting mine ore rarity assertion")
else:
    _common_ores = MINE_ORES.get("Iron", 0) + MINE_ORES.get("Copper", 0)
    _rare_ores = (
        MINE_ORES.get("Silver", 0)
        + MINE_ORES.get("Gold", 0)
        + MINE_ORES.get("Gemstone", 0)
    )
    check("e2e: among pooled mines, Iron + Copper are at least as many as Silver + Gold + Gemstone",
          _common_ores >= _rare_ores,
          f"ores={dict(sorted(MINE_ORES.items()))} common={_common_ores} rare={_rare_ores}")

if not HAS_RIVERS_OR_COAST:
    print("  note: worlds have neither rivers nor coast; omitting Fishing Shack / Watermill assertion")
else:
    check("e2e: Fishing Shack and Watermill each occur at least once pooled",
          LANDMARK_KINDS.get("Fishing Shack", 0) >= 1 and LANDMARK_KINDS.get("Watermill", 0) >= 1,
          f"Fishing Shack={LANDMARK_KINDS.get('Fishing Shack', 0)} "
          f"Watermill={LANDMARK_KINDS.get('Watermill', 0)}")

_lh_count = LANDMARK_KINDS.get("Lighthouse", 0)
_other_max = max((cnt for k, cnt in LANDMARK_KINDS.items() if k != "Lighthouse"), default=0)
check("e2e: Lighthouse is not the single commonest landmark kind",
      bool(LANDMARK_KINDS) and _lh_count <= _other_max,
      f"Lighthouse={_lh_count} max_other={_other_max} top={_top_landmarks}")

if _n_seats < MIN_POOLED_SEATS:
    print(f"  note: pooled seats ({_n_seats}) < {MIN_POOLED_SEATS}; "
          f"omitting citadel share band assertion")
else:
    check("e2e: pooled citadel seat share lies between 4% and 18%",
          CITADEL_SHARE_BAND[0] <= _s_citadel <= CITADEL_SHARE_BAND[1],
          f"citadel={SEAT_FORMS['citadel']}/{_n_seats} ({100.0 * _s_citadel:.1f}%)")

check("e2e: every economic site carries boolean hidden_at_forge and worked_at_birth with opposite values",
      SITE_TOT["econ"] > 20 and not SITE_WRONG["econ_flags"],
      f"econ={SITE_TOT['econ']} err=" + "; ".join(SITE_WRONG["econ_flags"][:4]))
check("e2e: no flavour landmark carries hidden_at_forge or worked_at_birth",
      SITE_TOT["flavour"] > 20 and not SITE_WRONG["flavour_flags"],
      f"flavour={SITE_TOT['flavour']} err=" + "; ".join(SITE_WRONG["flavour_flags"][:4]))
check("e2e: no county has both an Iron/Copper Mine and a vein Mine",
      TOT["vein_mine"] > 0 and not SITE_WRONG["vein_overlap"],
      f"veins={TOT['vein_mine']} overlap=" + "; ".join(SITE_WRONG["vein_overlap"][:4]))

_share_keys = [f"mine:{o}" for o in sites.MINE_ORES] + list(sites.ECON_KINDS)
_share_bad = []
_share_checked = 0
for _skey in _share_keys:
    _tot_k, _hid_k = HIDDEN_POOL.get(_skey, [0, 0])
    _target = site_rarity.hidden_share(_skey)
    if _tot_k < MIN_HIDDEN_POOL:
        print(f"  note: pooled {_skey} has {_tot_k} (< {MIN_HIDDEN_POOL}); skipping hidden-share band check")
        continue
    _share_checked += 1
    _obs = _hid_k / _tot_k
    if _target <= 0.0:
        if _hid_k != 0:
            _share_bad.append(f"{_skey}={_hid_k}/{_tot_k} (want 0)")
    else:
        _half = max(HIDDEN_SHARE_MIN_BAND, HIDDEN_SHARE_SIGMA * math.sqrt(_target * (1.0 - _target) / _tot_k))
        _lo = max(0.0, _target - _half)
        _hi = min(1.0, _target + _half)
        if not (_lo - EPS <= _obs <= _hi + EPS):
            _share_bad.append(f"{_skey}={_hid_k}/{_tot_k} ({_obs:.2f} not in [{_lo:.2f},{_hi:.2f}])")
check("e2e: pooled hidden shares lie within loose bands of HIDDEN_SHARE for every kind with >= 10 sites",
      _share_checked > 0 and not _share_bad,
      f"checked={_share_checked} err=" + "; ".join(_share_bad))

print(f"  water_pts_and_envelope: {C3_TOT}")
check("e2e: every river county with >= 3 wilderness points has >= 1 river-biome point (unless river siting has no room)",
      C3_TOT["river_c_ge3"] > 0 and C3_TOT["river_c_with_pt"] > 0 and not C3_WRONG["river_min"],
      f"tot={C3_TOT} err=" + "; ".join(C3_WRONG["river_min"][:4]))
check("e2e: every coastal county has >= 1 coast-biome point (unless shore < SHORE_MIN or has no room)",
      C3_TOT["coast_c"] > 0 and C3_TOT["coast_c_with_pt"] > 0 and not C3_WRONG["coast_min"],
      f"tot={C3_TOT} err=" + "; ".join(C3_WRONG["coast_min"][:4]))
check("e2e: every Fortification blob carries envelope.county_wealth equal to its county's wealth (v=2)",
      C3_TOT["fort_env"] > 100 and not C3_WRONG["fort_env"],
      f"checked={C3_TOT['fort_env']} err=" + "; ".join(C3_WRONG["fort_env"][:4]))

if _OWN_WORK:
    shutil.rmtree(_WORK, ignore_errors=True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print("  " + f)
    sys.exit(1)
