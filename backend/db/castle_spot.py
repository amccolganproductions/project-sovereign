"""THE CASTLE'S SPOT (PLAN_CT D1, CT-1): one scorer seats a castle on its ground.

Pure: numpy, scipy.ndimage, shapely; no database and no stage rng (every weight and jitter is hashed on the fort id),
so a town plan that calls it draws exactly what it drew before. It reads a GROUND VIEW (`Ground`) of any town_plan
`_Plan`: the land rasters (h_land, grade_land, wet, stream_cells, scarp: passed in where the plan has not set them
yet) and its water geometry. `search` lists the NAMED defensible places in reach - CROWNS (local tops of the 12 m
smoothed ground), BRINKS (set back from a scarp's top edge so the footprint's edge meets the rock) and WATER sites
(set back from the water so the footprint just fits beside it, plus any seeded feature's centre) - measures each,
and keeps it only when a castle of the tier FITS on ground that can be floored (ROOM, the max-slope gate) and it is
DEFENSIBLE (cliff or water on DEFENDED_MIN bearings, falls on FALLS_MIN, or a fed moat site). `by_town` is the
fallback: the old ring by the town on the forge's side, the least fall first. Every row carries its measures, its
score and its reject reason (None: it qualifies); the caller takes the first qualifying row its own tests pass.
"""
import math
import zlib

import numpy as np
import shapely
from scipy import ndimage
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from db import castle_site as cs_
from db import town_plan as tp
from db.castle_grammar.curtain import BASE_H, SITE_CLEAR, STOREY_H

SPOT_VERSION = 1
# THE TABLES (one place). The nominal house (m), across x along: the along side runs the door's way (-z of the
# castle's frame), so a long house's door is at its end. (CT-3) corrected where a solved house exceeded it: the
# largest bbox of 60 solves a tier (synthetic household, after the cell carve) + 1 m, rounded up
ARCH_ROOM = {"tower": (28, 28), "hall_tower": (41, 37), "manor": (50, 50), "long_house": (51, 90),
             "courtyard_house": (73, 73), "h_plan": (85, 59), "double_court": (63, 100), "enclosure": (85, 85),
             "multi_ward": (95, 116), "palace": (120, 85)}
# (CT-3) the scorer's own yardsticks - the rays' reach (radius) and the brink and water set-backs (named) - keep CT-1's
# nominal, so the room correction above moves no candidate: only the ROOM tests read ARCH_ROOM
SCORER_ROOM = {"tower": (28, 28), "hall_tower": (38, 33), "manor": (48, 48), "long_house": (35, 85),
               "courtyard_house": (58, 70), "h_plan": (80, 55), "double_court": (58, 100), "enclosure": (85, 85),
               "multi_ward": (75, 110), "palace": (100, 80)}
LONG = ("long_house", "double_court", "multi_ward")      # along the contour, its door at an end
WIDE = ("h_plan", "palace", "hall_tower")                # its long side on the contour
# (D4, read by CT-3's pick) AFFINITY[ground][tier band] (tier 5 reads 4): a listed pair's weight, else AFFINITY_OTHER
AFFINITY = {"peak": {2: {"tower": 3.0, "hall_tower": 1.2}},
            "ridge": {2: {"long_house": 3.0, "tower": 1.0, "hall_tower": 1.0}, 3: {"double_court": 2.5, "long_house": 2.5},
                      4: {"multi_ward": 3.0, "enclosure": 1.0}},
            "scarp": {2: {"long_house": 2.0, "hall_tower": 1.5}, 3: {"long_house": 2.0, "double_court": 1.5, "h_plan": 1.2},
                      4: {"multi_ward": 2.0, "palace": 1.0}},
            "flat": {2: {"manor": 2.5, "hall_tower": 1.5}, 3: {"h_plan": 2.0, "courtyard_house": 2.0},
                     4: {"palace": 3.0, "multi_ward": 1.0}},
            "river": {2: {"manor": 2.5, "hall_tower": 1.5}, 3: {"courtyard_house": 2.5, "double_court": 1.5},
                      4: {"multi_ward": 2.5, "palace": 2.0}}}
AFFINITY_AS = {"spur": "ridge", "town": "flat", "coast": "river", "moat": "river"}
AFFINITY_OTHER = 0.45
# (PLAN_CT2 P1, the user 11-18: "we have some lovely castle designs, it would be a shame if they never showed up") A
# tier-2 seat on flat or river ground in a county this rich may also draw these tier-3 DESIGNS, each only where its
# footprint FITS the seat (`fits` holds it, as for the pool's own). Weights: tuned so about one tier-2 flat/river
# seat in four draws one. The lord's tier, household and retinue are NOT changed (the designs solve on the tier-2 manifest).
BORROW = {"courtyard_house": 0.85, "enclosure": 0.60, "h_plan": 0.80}
BORROW_WEALTH = 1.5
BORROW_KINDS = ("flat", "river")
# (D4) GRANDEUR 0..2 within the tier: the county's wealth leans the pick toward the grand or the bare
GRANDEUR = {2: {"tower": 0, "hall_tower": 1, "long_house": 1, "manor": 2},
            3: {"long_house": 0, "courtyard_house": 1, "h_plan": 2, "double_court": 2, "enclosure": 2},
            4: {"enclosure": 0, "multi_ward": 1, "palace": 2}}
# THE FLOOR (D6, the max-slope gate): a ward is floored at 1:8 at most, cut or filled REVET_MAX_M at most
WARD_GRADE = 0.125
REVET_MAX_M = 3.0
# THE OVERLOOKED CURTAIN (PLAN_CT2 2b.7, user 11-18 on 0e2effeb: "STILL carved into the hill. Attackers could basically
# jump into those walls"): no ground within OVERLOOK_BAND_M outside the curtain box stands above the ward's floor at the
# curtain + the wall walk (curtain.py's wall_h, BASE_H + STOREY_H: every curtain's wall box) - OVERLOOK_SLACK_M
OVERLOOK_BAND_M = 25.0
WALL_WALK_M = BASE_H + STOREY_H
OVERLOOK_SLACK_M = 1.0
FALL_GRADE, FALL_DROP_M, BANK_MARGIN_M = cs_.FALL_GRADE, cs_.FALL_DROP_M, cs_.BANK_MARGIN_M
MOAT_RELIEF_M, N_RAYS = cs_.MOAT_RELIEF_M, cs_.N_RAYS
# DEFENSIBLE (S2). Starting values, reported by CT-1 per relief class on the 64 fit seats.
HEIGHT_RELIEF_MIN_M = 3.0   # the land in reach (p95 - p5) rises less than this: HEIGHT scores nothing (flat ground)
HEIGHT_RELIEF_FULL_M = 9.0  # ... and counts in full this far above that
DEFEND_REACH_M = 20.0     # a cliff or water defends a bearing when it begins this near the footprint's edge
FALL_REACH_M = 70.0       # a bearing FALLS when the land drops FALL_DROP_M within the footprint's half + this
DEFENDED_MIN = 3          # (a) cliff or water on this many bearings
FALLS_MIN = 6             # (b) falls on this many (a real hilltop, not a bump of the flat's noise)
MOAT_WATER_M = 40.0       # (c) a moat site: level ground with fed water this near its footprint...
MOAT_BEARINGS = 9         # ... its own wet moat counted as this many defended bearings
WATER_PREF_M = 120.0      # (PLAN_ESTATES E1) an estate seat's WATER term: full at the bank, nothing this far past the footprint
MOAT_FEED_REACH_M = 120.0  # (E1 review B1) an estate moat's leat: fed water this far past the footprint may feed it...
MOAT_FEED_DROP_M = 3.0     # ... where its bank stands no more than this under the castle's ground (else a dry ditch)
CHANNEL_MIN_W = 5.0       # a channel this wide defends (a brook does not)
# (PLAN_ESTATES E2b, user 11-19 "let's be adventurous") RIVER-ISLAND seats: an island the water rings, or a bend whose
ISLAND_NECK_M = 100.0     # neck is this wide at most (a cut-off made there), scored very defensible: every bearing
ISLAND_TERM = 1.0         # defended and this term more (its weight hashed); its way in over a bridge
APPROACH_REACH_M = 40.0   # the approach is open: no rock, water or slope over FALL_GRADE this far past the footprint
APPROACH_MAX_DEG = 75.0   # no open approach within this of the way in: rejected
DOOR_OFF_MAX = 60.0       # an archetype is admitted only with its door within this of the approach
OVERLOOK_M = 2.0          # (CT-1 tune) a crown or brink this far below the town's nucleus is overlooked: rejected
EDGE_M = 11.0             # the footprint keeps inside the plan's inner box less 8 m (place_castle's `fit`)
CROWN_SMOOTH_M = 12.0     # crowns are read on the ground smoothed this wide (castle_site._crown's reading)
CROWN_TIE = cs_.CROWN_TIE_M  # ground within this of a window's top is that crown's (one per connected top)
CROWN_WIN_M = 40.0        # a crown is the top of its own 2 x this window
CROWN_MAX = 32            # the most prominent crowns offered (prominence over the RING_M window)
BIN_M = 40.0              # brink and water sites are thinned to one per this square
RING_M = 160.0            # PROMINENCE: the rise over this ring's mean
REGION_M = {"City": 450.0}  # the region past the wall's reach (else 300 m; a citadel within the reach)


def _h01(*parts):
    return (zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def pool(tier):
    """The tier's archetypes (castle_grammar.assemble.REGISTRY, by name)."""
    from db.castle_grammar.assemble import REGISTRY
    return [n for n, _w, _m in REGISTRY.get(max(1, min(5, int(tier))), REGISTRY[1])]


def affinity(kind, tier, arch):
    """(D4) The ground's weight on an archetype of the tier (CT-3's pick multiplies REGISTRY's by it)."""
    if int(tier) <= 1:
        return 1.0
    if arch == "enclosure" and kind == "moat":
        return 0.2                # (its style is hard moat: False, arch_enclosure.py)
    return AFFINITY.get(AFFINITY_AS.get(kind, kind), {}).get(min(4, int(tier)), {}).get(arch, AFFINITY_OTHER)


def smallest(tier):
    """The tier's smallest house (ARCH_ROOM's area): the one a ground with no room for any admits."""
    return min(pool(tier), key=lambda a: ARCH_ROOM[a][0] * ARCH_ROOM[a][1])


def holds(fits, tier):
    """(PLAN_CT2 T9) `fits` was read for this tier's pool: it names one of the pool and nothing outside it (and the
    tier-2 borrowed designs). False on a ground whose spot was searched for another tier (the forge's)."""
    pl, ok = set(pool(tier)), set(pool(tier)) | (set(BORROW) if int(tier) == 2 else set())
    return bool(pl & set(fits)) and set(fits) <= ok


def packet_fits(pk, tier):
    """(PLAN_CT2 T9) `fits` for `tier` at a town seat's stamped spot, read on its ground packet (town_plan.castle_ground:
    the town's natural ground round the spot, the very rasters the spot's search read): the search's own room test
    (`fits`, the spot's approach, axis and defended bearings) for a castle whose tier is not the one the forge searched
    the spot for (the player's own seat on another tier, a tier changed since). A by-the-town spot admits the pool, its
    door to the town (by_town); a spot with room for none: the smallest, its door on the approach. The square read is
    the packet's own crop of the town's grid, read as it is (no resampling: the cells the forge's search read), moved to
    the crop's origin; EDGE_M off every edge of the crop, so a house is never admitted off it."""
    import types
    from shapely import affinity as sa
    sp, c, ras = pk.get("spot") or {}, float(pk["c"]), pk["rasters"]
    appr = float(sp.get("approach_deg") or 0.0)
    if sp.get("source") == "town":
        return {a: {"turn_deg": round(appr, 1), "door_off": 0.0} for a in pool(tier)}
    g0 = np.asarray(pk["g_origin"], dtype=float)
    ni, nj = ras["h_land"].shape
    n = max(ni, nj)              # (Ground reads a square grid: the crop padded, the padding never ok)
    X, Z = np.meshgrid(np.arange(n) * c, np.arange(n) * c)
    sq = {k: np.pad(ras[k], ((0, n - ni), (0, n - nj)), mode="edge") for k in ("h_land", "grade_land", "scarp", "wet", "stream_cells")}
    mv = lambda g: None if g is None else sa.translate(g, -g0[0], -g0[1])  # noqa: E731
    P = types.SimpleNamespace(c=c, X=X, Z=Z, size=float(n - 1) * c, tribs=[], coast={"kind": pk.get("coast_kind")}, **sq,
                              **{k: mv(pk.get(k)) for k in ("river_poly", "sea", "streams", "water_all")})
    G = Ground(P)
    G.ok &= (X >= EDGE_M) & (X <= (nj - 1) * c - EDGE_M) & (Z >= EDGE_M) & (Z <= (ni - 1) * c - EDGE_M)
    out = fits(G, np.asarray(pk["k"], dtype=float) - g0, tier, appr, sp.get("axis_deg"),
               list(sp.get("cliff_deg") or []) + list(sp.get("water_deg") or []))
    return out or {smallest(tier): {"turn_deg": round(appr, 1), "door_off": 0.0, "no_room": True}}


def pick_weight(ground, tier, county_wealth, arch):
    """(D4, CT-3) The ground's factor on REGISTRY's weight of `arch` in assemble's pick: 0 where the ground's `fits`
    has no room for it (a ground with no fits at all - no seat held even the smallest house - admits only the pool's
    smallest), else AFFINITY x WEALTH, exp(0.8 (county_wealth - 1.4) (g - mean g)), g = GRANDEUR in the tier."""
    tier, fits, pl = max(1, min(5, int(tier))), ground.get("fits") or {}, pool(tier)
    if tier == 2 and arch in BORROW:          # (PLAN_CT2 P1) a borrowed tier-3 design: its own room, ground and wealth
        kind = (fits.get(arch) or {}).get("kind") or ground.get("kind") or "flat"
        ok = arch in fits and AFFINITY_AS.get(kind, kind) in BORROW_KINDS and float(county_wealth) >= BORROW_WEALTH
        return BORROW[arch] if ok else 0.0
    if not (arch in fits if fits else arch == smallest(tier)):
        return 0.0
    gr = GRANDEUR.get(min(4, tier), {})
    g = [float(gr.get(a, 1)) for a in pl]
    kind = (fits.get(arch) or {}).get("kind") or ground.get("kind") or "flat"     # (a lone house's own seat's kind)
    return affinity(kind, tier, arch) * math.exp(
        0.8 * (float(county_wealth) - 1.4) * (float(gr.get(arch, 1)) - sum(g) / len(g)))


def ground(spot):
    """(D4) The envelope's `ground` from a town seat's stamped spot (D9 stamps it at forge)."""
    return {k: spot.get(k) for k in ("kind", "fits", "moat", "along_m", "across_m", "axis_deg", "approach_deg")}


def lone_ground(fort_id, setting, joint, tier):
    """(CT-3, a LONE castle: crown_rule >= 2, no town junctions) The ground its pick reads, before any house is
    solved. For each house of the tier's pool (ARCH_ROOM, turn 0: a lone house never turns), castle_site's own seat
    search (_seat: the best qualifying place, ROOM on floorable ground its gate) on the site as that house's plan
    reads it - the pre-wrap grounds size (GROUNDS_SIZE_BY_TIER), or the size finish grows it to round a house too
    big for that square (GROUNDS_FACTOR x its longer side) - "the highest part of the map that is actually flat
    enough" for IT. `fits`: the houses some seat holds, each with its seat's kind (the pick's AFFINITY reads it),
    source, point and moat; none held: no fits (the pick then takes the smallest). kind / moat: the smallest's."""
    from db.castle_grammar.assemble import GROUNDS_FACTOR
    from db.castle_plan import GROUNDS_SIZE_BY_TIER
    base, Ps, fits, top = GROUNDS_SIZE_BY_TIER.get(int(tier), 90.0), {}, {}, None
    reach, st_tier = float(setting.get("crown_reach", cs_.CROWN_REACH)), int(setting.get("tier") or 1)
    from db import estate
    est = estate.marked(setting, joint)
    for a in sorted(pool(tier) + (list(BORROW) if int(tier) == 2 else []), key=lambda a: (ARCH_ROOM[a][0] * ARCH_ROOM[a][1], a)):
        S = max(base, float(math.ceil(GROUNDS_FACTOR * max(ARCH_ROOM[a]) - 1e-6)))
        rows = []
        if est:
            # (PLAN_ESTATES E1) an estate's ground is ONE plan whatever the grounds' size: the house's own seat on it
            rows.append(estate.seat(str(fort_id), setting, ARCH_ROOM[a], tier=int(tier))[1])
        # (a house the square cannot hold grows its grounds to a size its solve alone settles - each size another
        # hill - so it is admitted only where a seat holds it both midway and at the nominal's size)
        for S_ in ([] if est else [S] if S <= base else [float(math.ceil((base + S) / 2.0)), S]):
            # (site-window) a lone rule-2 castle's seat is sought over its window, as castle_site.build seeks it
            got = cs_.window_seat(str(fort_id), setting, S_, ARCH_ROOM[a]) if cs_.windowed(setting, joint) else None
            if got:
                rows.append(got[3])
                continue
            if S_ not in Ps:
                Ps[S_] = cs_._plan(str(fort_id), setting, S_)
            P = Ps[S_]
            rows.append(cs_._seat(P, cs_._local_joint(joint, P.C), reach, ARCH_ROOM[a], st_tier, str(fort_id))[1])
        row = rows[0]
        top = top or row
        if all(r["reject"] is None for r in rows):
            fits[a] = {"turn_deg": 0.0, "kind": row.get("kind"), "source": row.get("source"), "k": row.get("k"),
                       "moat": bool(row.get("moat")), "size": S}
    return {"kind": top.get("kind"), "fits": fits, "moat": bool(top.get("moat")), "axis_deg": top.get("axis_deg"),
            "approach_deg": top.get("approach_deg"), "lone": True}


def margin(c):
    """ROOM_MARGIN_M (S5): the curtain's clearance, one grid cell and a metre, a side."""
    return SITE_CLEAR + float(c) + 1.0


def floor(h, c):
    """(D6) The ward's floor: the ground with every bump and hollow narrower than a 1:8 cone of radius
    REVET_MAX_M / WARD_GRADE cut or filled (a cone opening, then closing: bounded); a cell is FLOORABLE where
    that floor lies within REVET_MAX_M of the ground. -> (floor, floorable). A steady slope passes the cone, so
    `fits` also holds a footprint's ground within REVET_MAX_M of a plane no steeper than WARD_GRADE."""
    k = max(1, int(round(REVET_MAX_M / WARD_GRADE / float(c))))
    st = -WARD_GRADE * float(c) * np.array([[2 ** 0.5, 1.0, 2 ** 0.5], [1.0, 0.0, 1.0], [2 ** 0.5, 1.0, 2 ** 0.5]])

    def run(a, op):
        for _ in range(k):
            a = op(a, structure=st, mode="nearest")
        return a
    f = run(run(run(run(np.asarray(h, dtype=float), ndimage.grey_erosion), ndimage.grey_dilation),
                ndimage.grey_dilation), ndimage.grey_erosion)
    return f, np.abs(f - h) <= REVET_MAX_M


class Ground:
    """A ground view of a town_plan _Plan (D1). `m`: measures the plan has not set yet (town_plan's
    _ground_measures of its natural ground, read in place_castle before build_terrain)."""

    def __init__(self, P, m=None):
        m = m or {}

        def g(k):
            return m[k] if k in m else getattr(P, k)
        self.c, self.X, self.Z, self.n, self.size = float(P.c), P.X, P.Z, P.X.shape[0], float(P.size)
        self.h, self.grade, self.rock = g("h_land"), g("grade_land"), g("scarp")
        wet, sc = g("wet"), g("stream_cells")

        def cells(geom):
            if geom is None or geom.is_empty:
                return np.zeros(self.X.shape, dtype=bool)
            return shapely.contains_xy(geom, self.X.ravel(), self.Z.ravel()).reshape(self.X.shape)
        ch = [LineString(t["line"]).buffer(t["W"] / 2.0, cap_style=2) for t in getattr(P, "tribs", None) or []
              if float(t["W"]) >= CHANNEL_MIN_W]
        self.river_poly, self.sea, self.chan = P.river_poly, P.sea, unary_union(ch) if ch else None
        self.deep = wet | cells(self.chan)          # river, sea, a channel CHANNEL_MIN_W wide
        low = P.sea if P.sea is not None and (getattr(P, "coast", None) or {}).get("kind") != "cliff" else None
        fed = cells(P.river_poly) | cells(P.streams) | cells(low)
        anyw = wet | sc | cells(P.water_all)
        self.d_any = ndimage.distance_transform_edt(~anyw) * self.c if anyw.any() else np.full(wet.shape, 1e4)
        self.d_fed = ndimage.distance_transform_edt(~fed) * self.c if fed.any() else np.full(wet.shape, 1e4)
        self.hs = ndimage.uniform_filter(self.h, max(1, int(round(CROWN_SMOOTH_M / self.c))), mode="nearest")
        self.floor, self.floorable = floor(self.h, self.c)
        S = self.size
        self.ok = (~anyw & ~self.rock & (self.grade <= FALL_GRADE) & self.floorable & (self.d_any >= BANK_MARGIN_M)
                   & (self.X >= EDGE_M) & (self.X <= S - EDGE_M) & (self.Z >= EDGE_M) & (self.Z <= S - EDGE_M))
        self.anyw = anyw

    def idx(self, pts):
        pts = np.asarray(pts, dtype=float)
        j, i = np.rint(pts[..., 0] / self.c).astype(int), np.rint(pts[..., 1] / self.c).astype(int)
        inn = (i >= 0) & (i < self.n) & (j >= 0) & (j < self.n)
        return np.clip(i, 0, self.n - 1), np.clip(j, 0, self.n - 1), inn

    def at(self, A, p):
        i, j, _ = self.idx(p)
        return float(A[i, j])


def island_view(P):
    """(PLAN_ESTATES E2b, the user 11-19: "a natural river island big enough ... or a bend whose neck can be cut") The
    land P's water rings (its water as Ground reads it: wet, stream cells, water_all), cached on P: `lab` the grid's island
    labels (0 none) and per label {kind "natural" (no dry path off the map's edge) or "neck" (a bend the water closes but
    for a neck ISLAND_NECK_M wide at most: `neck` the cut's two ends, on the water's centreline either side), `r_in` its
    inscribed radius (m), `pole` its farthest point from the water}."""
    got = getattr(P, "_islands", None)
    if got is not None:
        return got
    from db import castle_moat as cm, town_castle as tc
    c = float(P.c)
    # (review B3) only the streams CHANNEL_MIN_W wide or more ring an island: the estate's router bridges a stream, but
    # lays no crossing over the river or the sea yet - an island there would have no way in
    lines = [(t["line"], float(t["W"])) for t in getattr(P, "tribs", None) or [] if float(t["W"]) >= CHANNEL_MIN_W]
    w = shapely.contains_xy(unary_union([LineString(l_).buffer(W / 2.0) for l_, W in lines]), P.X.ravel(), P.Z.ravel()
                            ).reshape(P.X.shape) if lines else np.zeros(P.X.shape, dtype=bool)
    lab0, k = ndimage.label(~w)
    edge = set(np.unique(np.r_[lab0[0], lab0[-1], lab0[:, 0], lab0[:, -1]]).tolist())
    found = [("natural", (lab0 == q) & ~P.wet, None) for q in range(1, k + 1) if q not in edge]
    # a bend: two points of one stream's centreline (on the map, 2 m in) no more than ISLAND_NECK_M + its width apart
    # whose course between them runs at least 3x that (a loop, not a straight reach), the nearest pair - and (review)
    # the next nearest past it, up to 3 a stream: a hairpin wiggle never hides an oxbow
    run, inner = tc._running(P) if lines else [], P.mapbox.buffer(-2.0)
    for line, W in lines:
        for ln in [g for g in getattr(LineString(line).intersection(inner), "geoms", [LineString(line).intersection(inner)])
                   if g.geom_type == "LineString" and g.length >= 4.0 * c]:
            cum = np.arange(0.0, ln.length, c)
            q = np.array([ln.interpolate(float(t)).coords[0] for t in cum])
            d = np.hypot(q[:, None, 0] - q[None, :, 0], q[:, None, 1] - q[None, :, 1])
            dd = np.where((d <= ISLAND_NECK_M + W) & (cum[None, :] - cum[:, None] >= np.maximum(3.0 * d, 60.0)), d, np.inf)
            for _ in range(3):
                a, b = np.unravel_index(int(np.argmin(dd)), d.shape)
                if not np.isfinite(dd[a, b]):
                    break
                dd[a:b + 1, :] = dd[:, a:b + 1] = np.inf
                poly = shapely.Polygon(q[a:b + 1]).buffer(0)
                cut = LineString([q[a], q[b]]).buffer(c + W / 2.0)
                m = shapely.contains_xy(poly.difference(cut), P.X.ravel(), P.Z.ravel()).reshape(w.shape) & ~w & ~P.wet
                lab, n = ndimage.label(m)
                if n:
                    big = lab == 1 + int(np.argmax(ndimage.sum(m, lab, range(1, n + 1))))
                    if not (big[0].any() or big[-1].any() or big[:, 0].any() or big[:, -1].any()):    # (no map edge)
                        neck = [[round(float(v), 1) for v in q[a]], [round(float(v), 1) for v in q[b]]]
                        ends = [min(run, key=lambda s: s[1].distance(Point(p))) for p in neck]
                        found.append(("neck", big, neck, tc._flow(P, neck, ends, cm.WALLED_WIDTH) is not None))
    P._leat_hf = None
    out, lab = {}, np.zeros(w.shape, dtype=int)
    for kind, m, neck, *cut in found:
        if not (m & (lab == 0)).any():
            continue
        dt = ndimage.distance_transform_edt(m) * c
        i, j = np.unravel_index(int(np.argmax(dt)), dt.shape)
        n = len(out) + 1
        lab[m & (lab == 0)] = n
        out[n] = {"kind": kind, "neck": neck, "r_in": round(float(dt[i, j]), 1), "cut": bool(cut and cut[0]),
                  "pole": [round(float(P.X[i, j]), 1), round(float(P.Z[i, j]), 1)]}
    P._islands = {"lab": lab, "list": out}
    return P._islands


def island_at(P, K, r=None):
    """(E2b) The island (island_view's record) K stands on, or None; with `r` (review B4) only when the disc of r about
    K is all that island's and keeps a moat's half width and berm off its neck (a house on it, at any turn)."""
    from db import castle_moat as cm
    v = island_view(P)
    i, j = int(np.clip(round(float(K[1]) / P.c), 0, v["lab"].shape[0] - 1)), int(np.clip(round(float(K[0]) / P.c), 0, v["lab"].shape[1] - 1))
    q = v["list"].get(int(v["lab"][i, j]))
    if q is None or r is None:
        return q
    on = v["lab"][np.hypot(P.X - float(K[0]), P.Z - float(K[1])) <= r] == v["lab"][i, j]
    clear = q["neck"] is None or LineString(q["neck"]).distance(Point(K)) >= r + cm.WALLED_WIDTH / 2.0 + cm.WALLED_BERM
    return q if on.all() and clear else None


def radius(tier, c):
    """The footprint's reach for the rays: the pool's median house, as a disc, plus the margin."""
    return float(np.median([0.5 * math.sqrt(SCORER_ROOM[a][0] * SCORER_ROOM[a][1]) for a in pool(tier)])) + margin(c)


def _box(G, K, t, ac, al, m):
    """The curtain box's cells (house ac x al + the margin, door to bearing t, at K) -> (U, V, i, j, inn, d, p)."""
    d, p = tp._u(t), tp._perp(tp._u(t))
    U, V = np.meshgrid(np.arange(-(ac / 2.0 + m), ac / 2.0 + m + 0.01, G.c),
                       np.arange(-(al / 2.0 + m), al / 2.0 + m + 0.01, G.c))
    U, V = U.ravel(), V.ravel()
    return (U, V) + G.idx(np.asarray(K, dtype=float) + U[:, None] * p + V[:, None] * d) + (d, p)


def _plane(U, V, hh):
    """The ward's plane: the least-squares tilt of its ground, held to WARD_GRADE -> (gu, gv)."""
    gu, gv = np.linalg.lstsq(np.c_[U, V, np.ones(len(U))], hh, rcond=None)[0][:2]
    gr = math.hypot(gu, gv)
    return (gu * WARD_GRADE / gr, gv * WARD_GRADE / gr) if gr > WARD_GRADE else (gu, gv)


def overlook(G, K, t, ac, al, m):
    """(PLAN_CT2 2b.7) How far (m, 0: none) the ground in a band OVERLOOK_BAND_M wide outside the curtain box (_room's)
    rises above the ward's floor at the curtain + WALL_WALK_M - OVERLOOK_SLACK_M. The floor there is the estimate
    _room's ward test reads (ward_floor is laid later): its plane, set mid-way between the ground's highest and lowest
    rise off it (the floor cutting and filling least, within REVET_MAX_M where _room passes), at the box's nearest
    edge. The band is read on the ground the seat reads; off the grid it is unread."""
    U, V, i, j, inn, d, p = _box(G, K, t, ac, al, m)
    if not inn.any():
        return 0.0
    U, V, hh = U[inn], V[inn], G.h[i[inn], j[inn]]
    gu, gv = _plane(U, V, hh)
    rs = hh - gu * U - gv * V
    f0, a_, b_, B = 0.5 * (float(rs.max()) + float(rs.min())), ac / 2.0 + m, al / 2.0 + m, OVERLOOK_BAND_M
    U, V = np.meshgrid(np.arange(-(a_ + B), a_ + B + 0.01, G.c), np.arange(-(b_ + B), b_ + B + 0.01, G.c))
    U, V = U.ravel(), V.ravel()
    Ue, Ve = np.clip(U, -a_, a_), np.clip(V, -b_, b_)
    dd = np.hypot(U - Ue, V - Ve)
    band = (dd > 0.0) & (dd <= B)
    i, j, inn = G.idx(np.asarray(K, dtype=float) + U[band][:, None] * p + V[band][:, None] * d)
    if not inn.any():
        return 0.0
    top = gu * Ue[band] + gv * Ve[band] + f0 + WALL_WALK_M - OVERLOOK_SLACK_M
    return round(max(0.0, float((G.h[i, j] - top)[inn].max())), 2)


def _room(G, K, t, ac, al, m, ok=None, over=True):
    """A house ac x al, turned so its door faces bearing t, with the margin round it, at K: wholly on ground
    that is dry, BANK_MARGIN_M off water, not rock, no steeper than FALL_GRADE and FLOORABLE (`ok`: another
    such mask, a lone castle's - castle_site._seat); its own pad falling 2 x REVET_MAX_M at most; the ward
    within REVET_MAX_M of a plane no steeper than WARD_GRADE; (P2, `over`) its curtain not OVERLOOKED (overlook:
    0e2effeb's cut into the hill). Rule-2 seats only call it (castle_site._seat, fits)."""
    ok = G.ok if ok is None else ok
    U, V, i, j, inn, _d, _p = _box(G, K, t, ac, al, m)
    if not inn.all() or not ok[i, j].all():
        return False
    hh = G.h[i, j]
    house = (np.abs(U) <= ac / 2.0) & (np.abs(V) <= al / 2.0)
    if float(np.ptp(hh[house])) > 2.0 * REVET_MAX_M:
        return False
    gu, gv = _plane(U, V, hh)
    if float(np.ptp(hh - gu * U - gv * V)) > 2.0 * REVET_MAX_M:
        return False
    return not over or overlook(G, K, t, ac, al, m) <= 0.0


def fits(G, K, tier, approach, axis=None, defended=()):
    """(D1, D4) {archetype: {turn_deg, door_off}}: each of the tier's pool at the turn (the compass bearing its
    door faces) nearest the approach - the contour turns, the approach itself, 30 deg steps - at which it has
    ROOM, its door within DOOR_OFF_MAX of the approach and never on a defended bearing."""
    m, out = margin(G.c), {}
    for a in pool(tier) + (list(BORROW) if int(tier) == 2 else []):      # (PLAN_CT2 P1) + the borrowed designs' room
        ac, al = ARCH_ROOM[a]
        ts = {round(approach % 360.0, 1)} | {30.0 * k for k in range(12)}
        if axis is not None and a in LONG:
            ts |= {round(axis % 360.0, 1), round((axis + 180.0) % 360.0, 1)}
        if axis is not None and a in WIDE:
            ts |= {round((axis + 90.0) % 360.0, 1), round((axis + 270.0) % 360.0, 1)}
        for off, t in sorted((tp._adiff(t, approach), t) for t in ts):
            if off > DOOR_OFF_MAX:
                break
            if any(tp._adiff(t, b) < 180.0 / N_RAYS for b in defended):
                continue
            if _room(G, K, t, ac, al, m):
                out[a] = {"turn_deg": round(t, 1), "door_off": round(off, 1)}
                break
    if not any(a in out for a in pool(tier)):
        out = {}           # (PLAN_CT2 P1) a borrowed design never qualifies a seat the tier's own pool cannot hold
    return out


def _span(G, K, b):
    """The run of buildable ground through K along bearing b, both ways (m)."""
    rs, tot = np.arange(0.0, 250.0, G.c), 0.0
    for s in (1.0, -1.0):
        i, j, inn = G.idx(np.asarray(K, dtype=float) + s * np.outer(rs, tp._u(b)))
        okk = G.ok[i, j] & inn
        L = len(rs) if okk.all() else int(np.argmin(okk))
        tot += float(rs[L - 1]) if L else 0.0
    return round(tot, 1)


def measure(G, K, N, r_f, estate=False):
    """The measures at K (D1): its level, the 16 rays (falls, cliff and water bearings), the approach (the
    open bearing nearest the way to N), the ground's kind and axis (castle_site._relief, + peak / river /
    coast / moat), its relief and whether it is a fed moat site. (PLAN_ESTATES E1, user 11-19: a moat is FILLED
    where water lies within MOAT_WATER_M of the ring OR the ground is flat) `estate`: `moat` by that OR rule (its
    kind still the fed moat site's)."""
    K = np.asarray(K, dtype=float)
    h0, bN = G.at(G.hs, K), tp._brg(*(np.asarray(N, dtype=float) - K))
    B = np.array([360.0 * k / N_RAYS for k in range(N_RAYS)] + [bN])
    rs = np.arange(2.0, r_f + FALL_REACH_M, 2.0)
    u = np.stack([np.sin(np.radians(B)), -np.cos(np.radians(B))], 1)
    i, j, inn = G.idx(K[None, None, :] + rs[None, :, None] * u[:, None, :])
    hh, gg, rk, dp = G.h[i, j], G.grade[i, j], G.rock[i, j] & inn, G.deep[i, j] & inn
    near, way = rs <= r_f + DEFEND_REACH_M, rs <= r_f + APPROACH_REACH_M
    falls = h0 - hh.min(1) >= FALL_DROP_M
    steep = falls & (gg.max(1) >= FALL_GRADE)
    cliff = falls & (rk & near).any(1)
    water = (dp & near).any(1)
    opn = ~(rk | dp)[:, way].any(1) & (gg[:, way].max(1) < FALL_GRADE) & inn[:, way].all(1)
    f16, dfd = falls[:N_RAYS], (cliff | water)[:N_RAYS]
    kind, axis, _fall, _neck = cs_._relief([(float(B[k]), bool(falls[k]), bool(steep[k]), None) for k in range(N_RAYS)])
    ii, jj, _ = G.idx(K)
    w = max(1, int(round(r_f / G.c)))
    win = G.h[max(0, ii - w):ii + w + 1, max(0, jj - w):jj + w + 1]
    relief = float(np.percentile(win, 95) - np.percentile(win, 5))
    moat = bool(relief <= MOAT_RELIEF_M and G.at(G.d_fed, K) <= r_f + MOAT_WATER_M)
    est = {}
    if estate:
        # (E1 review B1) FLAT is the site's setting, not its own floor (level on a crown's top too): no bearing falls and
        # the ground out past the moat's ring is level. FEED: a moat fills only from water it can be led from (a leat
        # from upstream, user: "filled near the bank top, never a puddle at the bottom") - fed water within
        # MOAT_FEED_REACH_M of the ring whose bank stands no more than MOAT_FEED_DROP_M under the castle's ground.
        # Water near, or flat ground, forces the moat (user 11-19); it is wet only where fed (castle_site._reading)
        wf = max(1, int(round((r_f + MOAT_WATER_M) / G.c)))
        wide = G.h[max(0, ii - wf):ii + wf + 1, max(0, jj - wf):jj + wf + 1]
        flat = bool(not f16.any() and float(np.percentile(wide, 95) - np.percentile(wide, 5)) <= MOAT_RELIEF_M)
        wr = max(1, int(round((r_f + MOAT_FEED_REACH_M) / G.c)))
        sl = (slice(max(0, ii - wr), ii + wr + 1), slice(max(0, jj - wr), jj + wr + 1))
        bank = G.d_fed[sl] <= 2.0 * G.c
        feed = bool(bank.any() and float(G.h[sl][bank].max()) >= h0 - MOAT_FEED_DROP_M)
        moat = moat and feed
        est = {"fed_site": moat, "feed": feed, "flat_setting": flat}
        moat = moat or flat or (feed and G.at(G.d_fed, K) <= r_f + MOAT_WATER_M)
    fed_site = est.get("fed_site", moat)
    if f16.all():
        kind = "peak"
    elif kind == "flat" and (water[:N_RAYS].any() or fed_site):
        pk = Point(K)
        dw = [(g.distance(pk), nm) for g, nm in ((G.river_poly, "river"), (G.sea, "coast"), (G.chan, "moat"))
              if g is not None and not g.is_empty]
        kind = min(dw)[1] if dw and water[:N_RAYS].any() else "moat"
    opens = [k for k in range(len(B)) if opn[k]]
    ka = min(opens, key=lambda k: (tp._adiff(B[k], bN), k)) if opens else None
    appr = float(B[ka]) if ka is not None and tp._adiff(B[ka], bN) <= APPROACH_MAX_DEG else None
    return {**est, "k": [round(float(K[0]), 1), round(float(K[1]), 1)], "h0": h0, "kind": kind,
            "axis_deg": None if axis is None else round(float(axis), 1),
            "cliff_deg": [round(float(b), 1) for b in B[:N_RAYS][cliff[:N_RAYS]]],
            "water_deg": [round(float(b), 1) for b in B[:N_RAYS][water[:N_RAYS] & ~cliff[:N_RAYS]]],
            "falls": int(f16.sum()), "defended": int(dfd.sum()), "other_falls": int((f16 & ~dfd).sum()),
            "moat": moat, "relief_m": round(relief, 1), "approach_deg": None if appr is None else round(appr, 1),
            "r_m": round(r_f, 1)}


def _thin(pts, rank):
    """One point per BIN_M square, the best-ranked (ties: the first)."""
    keep, seen = [], set()
    for o in np.argsort(-np.asarray(rank, dtype=float), kind="stable"):
        key = (int(pts[o][0] // BIN_M), int(pts[o][1] // BIN_M))
        if key not in seen:
            seen.add(key)
            keep.append(pts[o])
    return keep


def named(G, N, reach, tier, extra=()):
    """(D1) The named places in reach of N: [(source, K)] - crowns, brinks, water sites, the seeded ones."""
    c, m = G.c, margin(G.c)
    near = np.hypot(G.X - N[0], G.Z - N[1]) <= reach
    reg, out = near & G.ok, []
    w = 2 * int(round(CROWN_WIN_M / c)) + 1
    # (a crown on ground that cannot be floored is listed, and `fits` refuses it: the table says "no room";
    # within a window of the map's edge a "top" is only the edge of ground rising on past it)
    ein = np.minimum(np.minimum(G.X, G.size - G.X), np.minimum(G.Z, G.size - G.Z)) >= CROWN_WIN_M
    top = near & ein & ~G.anyw & ~G.rock & (G.hs >= ndimage.maximum_filter(G.hs, w, mode="nearest") - CROWN_TIE)
    lab, k = ndimage.label(top)
    if k:
        prom = G.hs - ndimage.uniform_filter(G.hs, 2 * int(round(RING_M / c)) + 1, mode="nearest")
        best = ndimage.maximum_position(G.hs, lab, range(1, k + 1))
        best = sorted(best, key=lambda q: (-float(prom[q]), q))[:CROWN_MAX]
        out += [("crown", np.array([float(G.X[q]), float(G.Z[q])])) for q in best]
    sets = sorted({min(SCORER_ROOM[a]) / 2.0 + m for a in pool(tier)})
    sets = [sets[0], sets[-1]] if len(sets) > 1 else sets
    if G.rock.any():
        dist, (ri, rj) = ndimage.distance_transform_edt(~G.rock, return_indices=True)
        edge = ~G.rock & (dist <= 1.5) & (G.h > G.h[ri, rj]) & (np.hypot(G.X - N[0], G.Z - N[1]) <= reach + 60.0)
        if edge.any():
            q = np.stack([G.X[edge], G.Z[edge]], 1)
            v = q - np.stack([G.X[ri[edge], rj[edge]], G.Z[ri[edge], rj[edge]]], 1)
            v /= np.maximum(np.hypot(v[:, 0], v[:, 1]), 1e-9)[:, None]
            for r in sets:
                Ks = q + v * r
                i, j, inn = G.idx(Ks)
                good = inn & reg[i, j]
                out += [("brink", p) for p in _thin(Ks[good], G.hs[i, j][good])]
    wd = (G.deep | (G.d_fed <= 0.0)).astype(float)
    for r in sets:
        ring = reg & (G.d_any >= BANK_MARGIN_M + r) & (G.d_any < BANK_MARGIN_M + r + 2.0 * c)
        if ring.any():
            frac = ndimage.uniform_filter(wd, 2 * int(round((r + DEFEND_REACH_M) / c)) + 1, mode="constant")
            out += [("water", p) for p in _thin(np.stack([G.X[ring], G.Z[ring]], 1), frac[ring])]
    out += _seeded(extra)
    return out


def _seeded(extra):
    """The sites seeded for the castle: a point (CT-Tw's water) or a (source, point) pair (CT-T's land)."""
    return [(e[0], np.asarray(e[1], dtype=float)) if isinstance(e[0], str) else ("water", np.asarray(e, dtype=float))
            for e in extra or ()]


def score(G, row, N, brg0, fort_id, hreg, rw=None, water=False):
    """(D1) 1.0 HEIGHT (percentile among the region's dry land) + 0.5 PROMINENCE (the rise over the RING_M
    ring's mean / 15 m) + 1.0 DEFENDED ((defended bearings, a moat site 9, + 0.4 x other falls) / 12); in a
    town less 0.15 per 100 m past rw + 80 m and 0.2 x the bearing off the forge's / 180. Each weight scaled
    0.8..1.25 and a 0.05 jitter, hashed on the fort id: no rng is drawn.
    (PLAN_ESTATES E1, user 11-19: "the castle planner IRL would see the water as a prime place for a castle")
    `water` (an estate's seat): + 1.0 WATER, (1 - the fed water's distance past the footprint / WATER_PREF_M),
    its weight hashed the same way."""
    K = np.asarray(row["k"], dtype=float)
    wh, wp, wd = (0.8 + 0.45 * _h01(fort_id, "spot", nm) for nm in ("height", "prom", "defended"))
    pct = float(np.searchsorted(hreg, row["h0"])) / max(1, len(hreg))
    # (CT-Tw finding, orchestrator 11-17) height counts only where the land in reach really rises: on flat ground
    # the percentile ranks noise, and a bump 380 m up a brook beat the moated site seeded for the castle
    spread = float(hreg[int(0.95 * (len(hreg) - 1))] - hreg[int(0.05 * (len(hreg) - 1))]) if len(hreg) else 0.0
    pct *= float(np.clip((spread - HEIGHT_RELIEF_MIN_M) / HEIGHT_RELIEF_FULL_M, 0.0, 1.0))
    ring = [G.at(G.hs, K + RING_M * tp._u(22.5 * k)) for k in range(N_RAYS)]
    prom = float(np.clip((row["h0"] - float(np.mean(ring))) / 15.0, -1.0, 1.0))
    # (PLAN_ESTATES E1, review) an estate's water is counted ONCE, by its WATER term below: no moat-site credit here
    # (both together let a flat brook outscore a 15 m crown), its own water bearings still defended
    dfd = float(np.clip((max(row["defended"], MOAT_BEARINGS if row["moat"] and not water else 0)
                         + 0.4 * row["other_falls"]) / 12.0, 0.0, 1.0))
    if row.get("island"):         # (E2b) the water all round is the defence
        dfd = 1.0
    s = wh * pct + 0.5 * wp * prom + wd * dfd + 0.05 * _h01(fort_id, "spot", row["k"][0], row["k"][1])
    if row.get("island"):
        s += (0.8 + 0.45 * _h01(fort_id, "spot", "island")) * ISLAND_TERM
    if water:
        dw = max(0.0, G.at(G.d_fed, K) - float(row["r_m"]))
        wt = (0.8 + 0.45 * _h01(fort_id, "spot", "water")) * float(np.clip(1.0 - dw / WATER_PREF_M, 0.0, 1.0))
        s += wt
        row.update(water_m=round(dw, 1), water_pts=round(wt, 4))
    dist = float(np.hypot(*(K - np.asarray(N, dtype=float))))
    if rw is not None:
        s -= 0.15 * max(0.0, dist - (rw + 80.0)) / 100.0 + 0.2 * tp._adiff(tp._brg(*(K - N)), brg0) / 180.0
    row.update(score=round(s, 4), dist_m=round(dist, 1), height=round(pct, 3), prominence=round(prom, 3))
    return row


def search(G, N, brg0, tier, fort_id, reach, rw=None, extra=()):
    """(D1) Every named place in reach, measured and scored, best first (ties: the nearer): reject None
    where it qualifies (an open approach, DEFENSIBLE, and `fits` not empty), else the reason."""
    N = np.asarray(N, dtype=float)
    r_f = radius(tier, G.c)
    reg = (np.hypot(G.X - N[0], G.Z - N[1]) <= reach) & ~G.anyw
    hreg = np.sort(G.h[reg]) if reg.any() else np.sort(G.h.ravel())
    hN, rows = G.at(G.hs, N), []
    ext = _seeded(extra)
    for src, K in named(G, N, reach, tier, extra):
        row = measure(G, K, N, r_f)
        # (CT-Tw, CT-T) a site seeded FOR this castle (town_plan._castle_water / _castle_feature) is its place when
        # it qualifies
        seeded = any(src == s_ and np.allclose(np.asarray(K, dtype=float), e) for s_, e in ext)
        row.update(source=src, rise_m=round(row["h0"] - hN, 1), fits={}, seeded=bool(seeded))
        score(G, row, N, brg0, fort_id, hreg, rw)
        if row["approach_deg"] is None:
            row["reject"] = "no open approach"
        elif src != "water" and rw is not None and row["rise_m"] < -OVERLOOK_M:
            row["reject"] = "below the town"
        elif not (row["defended"] >= DEFENDED_MIN or row["falls"] >= FALLS_MIN or row["moat"]):
            row["reject"] = "undefended"
        else:
            row["fits"] = fits(G, K, tier, row["approach_deg"], row["axis_deg"], row["cliff_deg"] + row["water_deg"])
            row["reject"] = None if row["fits"] else "no room"
        rows.append(row)
    rows.sort(key=lambda r: (not (r.get("seeded") and r["reject"] is None), -r["score"], r["dist_m"], r["k"]))
    return rows


def by_town(G, N, brg0, tier, t0):
    """(D1) NOTHING QUALIFIES: the old ring by the town (t0 from N) within 90 deg of the forge's bearing, the
    least fall under the tier's smallest house first (then the nearer the bearing); dry ground only, no fit
    filter: every archetype admitted, its door to the town."""
    N, m = np.asarray(N, dtype=float), margin(G.c)
    small = min(pool(tier), key=lambda a: ARCH_ROOM[a][0] * ARCH_ROOM[a][1])
    ac, al = ARCH_ROOM[small]
    U, V = np.meshgrid(np.arange(-(ac / 2.0 + m), ac / 2.0 + m + 0.01, G.c),
                       np.arange(-(al / 2.0 + m), al / 2.0 + m + 0.01, G.c))
    rows = []
    for off in range(-90, 91, 10):
        K = N + tp._u((brg0 + off) % 360.0) * t0
        appr = tp._brg(*(N - K))
        d = tp._u(appr)
        i, j, inn = G.idx(K + U.ravel()[:, None] * tp._perp(d) + V.ravel()[:, None] * d)
        rows.append({"k": [round(float(K[0]), 1), round(float(K[1]), 1)], "source": "town", "kind": "town",
                     "h0": G.at(G.hs, K), "rise_m": round(G.at(G.hs, K) - G.at(G.hs, N), 1),
                     "fall_m": round(float(np.ptp(G.h[i, j])), 2), "off": off, "approach_deg": round(appr, 1),
                     "axis_deg": None, "cliff_deg": [], "water_deg": [], "falls": 0, "defended": 0, "moat": False,
                     "dist_m": round(float(t0), 1), "score": None, "r_m": round(radius(tier, G.c), 1),
                     "fits": {a: {"turn_deg": round(appr, 1), "door_off": 0.0} for a in pool(tier)},
                     "reject": None if inn.all() and not G.anyw[i, j].any() and not G.rock[i, j].any() else "wet"})
    rows.sort(key=lambda r: (r["reject"] is not None, r["fall_m"], abs(r["off"])))
    return rows


def spot(G, row, rw):
    """The stamped `spot` (D1) from a chosen row: stand inside | on_wall | apart (the ward more than 40 m past
    the wall's nominal reach; a by-the-town castle never apart); along_m / across_m the buildable run through
    it along its axis (else its approach) and across."""
    d, r = float(row["dist_m"]), float(row["r_m"])
    stand = "inside" if d + r <= rw else ("apart" if d - r > rw + 40.0 and row["source"] != "town" else "on_wall")
    keys = ("k", "source", "kind", "fits", "axis_deg", "cliff_deg", "water_deg", "approach_deg", "moat", "rise_m",
            "dist_m", "score", "defended", "falls")
    out = {k: row.get(k) for k in keys}
    ax = row["axis_deg"] if row.get("axis_deg") is not None else row["approach_deg"]
    out.update(v=SPOT_VERSION, stand=stand, along_m=_span(G, row["k"], ax), across_m=_span(G, row["k"], ax + 90.0))
    return out
