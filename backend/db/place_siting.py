"""Where a county's CASTLE, TOWN and VILLAGES stand (settlement-setting epic,
phase 1, 2026-10-04; new worlds only).

Until now the Fortification stood on the county centroid, the town on a random
road or river vertex (else anywhere in the polygon) and the villages half on a
random vertex, half anywhere -- no terrain was read. Each is now SCORED over
candidates read off the real geometry (the polygons, the Pass 2 roads, the
rivers and the exported heightfield, `settlement_setting.Terrain`):

  Fortification  the best defensible spot within FORT_REACH of the centroid:
                 high ground first (only the upper part of the candidates by
                 height is eligible), then a crest that stands above its
                 surroundings, a river bend or confluence within FORT_RIVER, a
                 coastal headland; never within FORT_EDGE of the polygon edge or
                 FORT_WATER of water (the castle's reach on the county map is
                 5.8-6.5). The centroid if nothing qualifies. The COUNTY keeps
                 its centroid as its x/y (its label point).
  Town           a bridge (a Pass 2 road crossing a river), a harbour on the
                 TRUE shore (the heightfield's water, lakes included), a road
                 junction, else a road or river point, else open ground; flat
                 (a city never on a hilltop, a town only on a gentle one);
                 TOWN_RING from the castle; in the dry interior; the county's
                 6-unit spacing kept.
  Villages       on a line that EXISTS at that point (the Pass 2 King's Road, a
                 river), else open flat ground; VILLAGE_RING from the town; at
                 least 12 apart (12 -> 9 -> 6, then fewer villages); never on a
                 castle; dry interior; not in a forest point's centre.

THE COAST BAND. A town or village stands either ON the shore (the
heightfield's water within SHORE_MAX) or clearly inland (>= INLAND_MIN), never
in between: a place 4 units from the sea is neither a harbour nor an inland
town, and its tier-3 map would show a coast it cannot reach. So has_sea
(settlement_setting.HAS_SEA_DIST) means "on the water".

PURE and keyed: every tie is broken by siting.unit over a stable key (the
county's name and centre), so nothing here draws from `random`.
"""
import bisect
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Point

from db import siting

FORT_REACH = 15.0
FORT_EDGE = 6.0
FORT_WATER = 6.5
FORT_STEP = 1.0
FORT_HIGH_SHARE = 0.4      # only the highest 40% of the candidates are eligible
FORT_RIVER = 3.0
FORT_BEND_DEG = 40.0
FORT_BEND_ARC = 4.0          # (PLAN_RIVERS_I I-c) rule >= 2 bend test window (+/- map units of arc)
FORT_BEND_STEP = 1.0         # arc-length station spacing (map units) under rule >= 2
LEVEL_MTN_LIFT_MAX_M = 19.0  # (fort_level_room) a mountain's tilt over the grounds past this: no level room (d < 11)
TOWN_RING = (9.5, 25.0)    # castle disk 5.8 + town disk 3.2, and the user's ~25
SEAT_JOINED = 0.50
SEAT_JOINED_CITY = 0.65
SEAT_CITADEL = 0.10
SEAT_CITADEL_HILL = 0.30
SEAT_JOINED_DIST = (0.95, 1.10)
SEAT_CITADEL_DIST = (0.35, 0.60)
SEAT_BEARING_STEPS = 36
SEAT_RAD_STEPS = 48
VILLAGE_RING = (10.0, 30.0)
VILLAGE_SPACING = (12.0, 9.0, 6.0)
VILLAGE_FORT_CLEAR = 9.0   # castle disk 5.8 + village disk 2.2 + 1
VILLAGE_FOREST_CLEAR = 7.0
SHORE_MAX = 2.8
INLAND_MIN = 6.5
STEP = 1.0
LINE_STEP = 1.0

KIND_BASE = {"bridge": 3.0, "harbour": 2.6, "junction": 2.2, "road": 1.2, "river": 1.0, "open": 0.0}
VILLAGE_BASE = {"road": 1.0, "river": 0.8, "harbour": 0.8, "open": 0.0}


def _grid(geom, step):
    """Grid points (step apart, keyed to the world grid) inside `geom`."""
    if geom is None or geom.is_empty:
        return np.zeros(0), np.zeros(0)
    minx, miny, maxx, maxy = geom.bounds
    xs = np.arange(math.floor(minx / step) * step, maxx + step, step)
    ys = np.arange(math.floor(miny / step) * step, maxy + step, step)
    if len(xs) == 0 or len(ys) == 0:
        return np.zeros(0), np.zeros(0)
    gx, gy = np.meshgrid(xs, ys)
    gx, gy = gx.ravel(), gy.ravel()
    shapely.prepare(geom)
    inside = shapely.contains_xy(geom, gx, gy)
    return gx[inside], gy[inside]


def _densify(paths, step=LINE_STEP):
    """Points every `step` along each path: (xs, ys, path index)."""
    xs, ys, ids = [], [], []
    for k, p in enumerate(paths or ()):
        if len(p) < 2:
            continue
        ln = LineString([(float(a), float(b)) for a, b in p])
        n = max(1, int(ln.length / step))
        for i in range(n + 1):
            q = ln.interpolate(i * ln.length / n)
            xs.append(q.x)
            ys.append(q.y)
            ids.append(k)
    return np.array(xs), np.array(ys), np.array(ids, dtype=np.int64)


def _jitter(key, xs, ys):
    """A keyed float in [0, 1) per point: the key's crc32 mixed with the point's
    coordinates (to 0.01), integer-hashed -- vectorised, no `random`."""
    import zlib
    k = np.uint64(zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF)
    ix = np.rint(np.asarray(xs, dtype=np.float64) * 100.0).astype(np.int64).astype(np.uint64)
    iy = np.rint(np.asarray(ys, dtype=np.float64) * 100.0).astype(np.int64).astype(np.uint64)
    m = np.uint64(0xFFFFFFFF)
    h = (k ^ ((ix * np.uint64(73856093)) & m) ^ ((iy * np.uint64(19349663)) & m)) & m
    h = ((h ^ (h >> np.uint64(16))) * np.uint64(0x45D9F3B)) & m
    h = ((h ^ (h >> np.uint64(16))) * np.uint64(0x45D9F3B)) & m
    h = h ^ (h >> np.uint64(16))
    return h.astype(np.float64) / 4294967296.0


def _min_dist(xs, ys, pts):
    if len(xs) == 0:
        return np.zeros(0)
    if not pts:
        return np.full(len(xs), np.inf)
    p = np.asarray(pts, dtype=np.float64)
    return np.hypot(xs[:, None] - p[None, :, 0], ys[:, None] - p[None, :, 1]).min(axis=1)


def _wet_dists(geo, xs, ys):
    """Distance to the county's water-facing edges (siting.build_wet)."""
    if geo._wet_geom is None or len(xs) == 0:
        return np.full(len(xs), np.inf)
    return shapely.distance(geo._wet_geom, shapely.points(xs, ys))


def _polyline_cum_arc(pts):
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    return cum


def _interp_at_arc(pts, cum, target_s):
    if target_s <= 0.0:
        return pts[0]
    if target_s >= cum[-1]:
        return pts[-1]
    j = bisect.bisect_right(cum, target_s) - 1
    if j < 0:
        j = 0
    elif j > len(pts) - 2:
        j = len(pts) - 2
    seg_len = cum[j + 1] - cum[j]
    if seg_len < 1e-12:
        return pts[j]
    t = (target_s - cum[j]) / seg_len
    return (
        pts[j][0] + t * (pts[j + 1][0] - pts[j][0]),
        pts[j][1] + t * (pts[j + 1][1] - pts[j][1]),
    )


def _point_seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def river_features(river_paths, river_course_rule=1):
    """[(x, y)] of the rivers' bends and confluences.

    Under rule 1 (default): bends are a turn of FORT_BEND_DEG over two vertices
    each side, and confluences are two or more paths ending at one point (exact
    legacy behaviour).

    Under rule >= 2 (PLAN_RIVERS_I I-c): bends are measured over +/- FORT_BEND_ARC
    map units of arc length (independent of vertex spacing/density), and
    confluences also detect a path ending on the interior of another path.
    """
    rule = 1 if river_course_rule is None else int(river_course_rule)
    if rule < 2:
        out = []
        ends = []
        for p in river_paths or ():
            if len(p) < 2:
                continue
            pts = [(float(a), float(b)) for a, b in p]
            ends.append(pts[-1])
            for i in range(2, len(pts) - 2):
                ax, ay = pts[i][0] - pts[i - 2][0], pts[i][1] - pts[i - 2][1]
                bx, by = pts[i + 2][0] - pts[i][0], pts[i + 2][1] - pts[i][1]
                la, lb = math.hypot(ax, ay), math.hypot(bx, by)
                if la < 1e-6 or lb < 1e-6:
                    continue
                cosang = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
                if math.degrees(math.acos(cosang)) >= FORT_BEND_DEG:
                    out.append(pts[i])
        for i, e in enumerate(ends):
            if any(math.hypot(e[0] - f[0], e[1] - f[1]) < 0.5 for f in ends[i + 1:]):
                out.append(e)
        return out

    out = []
    paths_pts = []
    ends = []
    arc = FORT_BEND_ARC
    step = FORT_BEND_STEP
    for p in river_paths or ():
        if len(p) < 2:
            continue
        pts = [(float(a), float(b)) for a, b in p]
        paths_pts.append(pts)
        ends.append(pts[-1])
        cum = _polyline_cum_arc(pts)
        total = cum[-1]
        if total < 2.0 * arc:
            continue
        s_hi = total - arc
        s_cands = []
        n_steps = int((s_hi - arc) / step)
        for k in range(n_steps + 1):
            s_cands.append(arc + k * step)
        if s_hi - s_cands[-1] > 1e-6:
            s_cands.append(s_hi)
        for si in cum[1:-1]:
            if arc <= si <= s_hi:
                s_cands.append(si)
        s_cands.sort()
        last_emit_s = None
        for s in s_cands:
            if last_emit_s is not None and s - last_emit_s < step - 1e-9:
                continue
            cur = _interp_at_arc(pts, cum, s)
            prv = _interp_at_arc(pts, cum, s - arc)
            nxt = _interp_at_arc(pts, cum, s + arc)
            ax, ay = cur[0] - prv[0], cur[1] - prv[1]
            bx, by = nxt[0] - cur[0], nxt[1] - cur[1]
            la, lb = math.hypot(ax, ay), math.hypot(bx, by)
            if la < 1e-6 or lb < 1e-6:
                continue
            cosang = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
            if math.degrees(math.acos(cosang)) >= FORT_BEND_DEG:
                out.append(cur)
                last_emit_s = s
    for i, e in enumerate(ends):
        if any(math.hypot(e[0] - f[0], e[1] - f[1]) < 0.5 for f in ends[:i]):
            continue
        if any(math.hypot(e[0] - f[0], e[1] - f[1]) < 0.5 for f in ends[i + 1:]):
            out.append(e)
            continue
        for j, other in enumerate(paths_pts):
            if j == i:
                continue
            if (math.hypot(e[0] - other[0][0], e[1] - other[0][1]) < 0.5
                    or math.hypot(e[0] - other[-1][0], e[1] - other[-1][1]) < 0.5):
                continue
            if any(_point_seg_dist(e[0], e[1], a[0], a[1], b[0], b[1]) < 0.5
                   for a, b in zip(other, other[1:])):
                out.append(e)
                break
    return out


def _ring_mean_heights(terrain, xs, ys, rad, n=8):
    a = np.arange(n) * (2.0 * math.pi / n)
    sx = xs[:, None] + rad * np.cos(a)[None, :]
    sy = ys[:, None] + rad * np.sin(a)[None, :]
    return terrain.heights(sx.ravel(), sy.ravel()).reshape(sx.shape).mean(axis=1)


def _water_share(terrain, xs, ys, rad, n=16):
    a = np.arange(n) * (2.0 * math.pi / n)
    sx = xs[:, None] + rad * np.cos(a)[None, :]
    sy = ys[:, None] + rad * np.sin(a)[None, :]
    land = terrain.is_land(sx.ravel(), sy.ravel()).reshape(sx.shape)
    return 1.0 - land.mean(axis=1)


def fort_candidates(geo, terrain, centroid):
    """The eligible spots (xs, ys): within FORT_REACH of the centroid, >=
    FORT_EDGE from the polygon edge, >= FORT_WATER from any water (the county's
    water-facing edges, and the heightfield's water when there is one)."""
    cx, cy = centroid
    region = geo.inner(FORT_EDGE)
    if region.is_empty:
        return np.zeros(0), np.zeros(0)
    region = region.intersection(Point(cx, cy).buffer(FORT_REACH, 32))
    xs, ys = _grid(region, FORT_STEP)
    if len(xs) == 0:
        return xs, ys
    ok = _wet_dists(geo, xs, ys) >= FORT_WATER
    if terrain is not None:
        ok &= terrain.wdists(xs, ys) >= FORT_WATER
    return xs[ok], ys[ok]


def fort_level_room(terrain, x, y, mountains=None):
    """(user 11-17, "move the castle at worldgen"; crown_rule >= 2 worlds) Will a fort here get castle grounds with room it
    can LEVEL - castle_site._seat's ROOM on ground castle_spot's 1:8 floor reaches within REVET_MAX_M - for even the
    tier's smallest house? The grounds are not read off the county map (a castle is a pixel or two of it): castle_site
    _plan DRAWS them from this point's relief record, so this reads the same record the way town_plan draws it. Ground
    town_plan calls hills or steep (relief8 >= 2.2 or slope >= 0.13: choose_landform) gets ONE coherent landform -
    crest, spur, benched hillside, valley floor - with its noise demoted, and holds a seat; ground below that is 'flat'
    and keeps B1's lumps of 1.5 + 4.5 relief8 m (_natural_terrain), which no 3 m cut or fill floors once they outgrow it;
    a mountain flank within reach tilts every grounds by 30 (1 - d / 30) m, unfloorable past LEVEL_MTN_LIFT_MAX_M. Against the
    real seat verdict (castle_spot.lone_ground, rule 2): agrees on 104 of the 116 lone fixture castles, passing 1 fall-back."""
    from db.castle_spot import REVET_MAX_M
    rel8, _top = terrain.ground(float(x), float(y))
    rel8 = float(rel8 or 0.0)
    if mountains is not None:
        d = float(shapely.distance(mountains, Point(float(x), float(y))))
        if d < 30.0 and 30.0 * (1.0 - d / 30.0) > LEVEL_MTN_LIFT_MAX_M:
            return False
    if rel8 >= 2.2 or float(terrain.slope(float(x), float(y)) or 0.0) >= 0.13:
        return True
    return 1.5 + 4.5 * rel8 <= REVET_MAX_M


def _fort_score(terrain, xs, ys, h, pct, centroid, key, features):
    """The fort's score: height percentile, prominence, water round it, a river near, the centroid's pull, keyed jitter."""
    cx, cy = centroid
    score = pct.copy()
    if terrain is not None:
        prom = h - _ring_mean_heights(terrain, xs, ys, 6.0)
        score += 0.6 * np.clip(prom / 3.0, -1.0, 1.0)
        score += 0.5 * np.clip((_water_share(terrain, xs, ys, 11.0) - 0.25) / 0.3, 0.0, 1.0)
    if features:
        score += 0.5 * (_min_dist(xs, ys, list(features)) <= FORT_RIVER)
    score -= 0.02 * np.hypot(xs - cx, ys - cy)
    score += 0.05 * _jitter(f"{key}|fort", xs, ys)
    return score


def site_fortification(geo, terrain, centroid, key, features=(), mountains=None, level=False):
    """(x, y) for the county's castle; the centroid when nothing qualifies. `level` (a crown_rule >= 2 forge,
    poi_generator): the best-scored candidate whose grounds have level room (fort_level_room) - of the high ground
    first, else of the rest by the same score; none in the county: today's choice, logged. Off: today's, byte for byte."""
    cx, cy = centroid
    xs, ys = fort_candidates(geo, terrain, centroid)
    if len(xs) == 0:
        return (float(cx), float(cy))
    if terrain is not None:
        # the pixel's own height (grid points sit on pixels): what "higher
        # ground" is measured by
        h = terrain.px_heights(xs, ys)
    elif mountains is not None:
        h = -shapely.distance(mountains, shapely.points(xs, ys))
    else:
        h = np.zeros(len(xs))
    n = len(xs)
    order = np.argsort(h, kind="stable")
    pct = np.empty(n)
    pct[order] = np.arange(n) / max(1, n - 1)
    keep = pct >= (1.0 - FORT_HIGH_SHARE) if n > 2 else np.ones(n, dtype=bool)
    # strictly above the median where the ground allows it (a tie at the median
    # is not "higher ground"); on a flat ring the upper share by rank stands
    above = keep & (h > float(np.median(h)))
    if above.any():
        keep = above
    score = _fort_score(terrain, xs[keep], ys[keep], h[keep], pct[keep], centroid, key, features)
    i = int(np.argmax(score))
    best = (float(xs[keep][i]), float(ys[keep][i]))
    if not level or terrain is None:
        return best
    # (crown_rule >= 2) the high ground in score order, then the rest: the first with level room wins
    tiers = [(xs[keep], ys[keep], score)]
    if (~keep).any():
        tiers.append((xs[~keep], ys[~keep], _fort_score(terrain, xs[~keep], ys[~keep], h[~keep], pct[~keep],
                                                        centroid, key, features)))
    for sx, sy, sc in tiers:
        for j in np.argsort(-sc, kind="stable"):
            if fort_level_room(terrain, sx[j], sy[j], mountains):
                return (float(sx[j]), float(sy[j]))
    print(f"[siting] {key}: no fort candidate has level room for its castle; the high ground's best kept")
    return best


def _band_ok(terrain, xs, ys):
    """On the shore or clearly inland (THE COAST BAND)."""
    if terrain is None or len(xs) == 0:
        return np.ones(len(xs), dtype=bool)
    wd = terrain.wdists(xs, ys)
    return (wd <= SHORE_MAX) | (wd >= INLAND_MIN)


def _flat_penalty(terrain, xs, ys, is_city):
    """A penalty for broken ground: relief above the hills line, and a hilltop
    (a city never; a town only gently). The slope is in `_pick`'s cheap score."""
    from db.settlement_setting import HILLS_REL8
    pen = np.zeros(len(xs))
    if terrain is None:
        return pen
    for i in range(len(xs)):
        rel, hilltop = terrain.ground(float(xs[i]), float(ys[i]))
        pen[i] += 0.5 * max(0.0, rel - HILLS_REL8) / HILLS_REL8
        if hilltop:
            pen[i] += 3.0 if is_city else 0.3
    return pen


def _pick(xs, ys, base, terrain, key, target, center, is_city, top=16, dist_scale=1.0):
    """The best candidate by base + flatness + distance preference + keyed
    jitter. Returns its index, or None."""
    if len(xs) == 0:
        return None
    d = np.hypot(xs - center[0], ys - center[1])
    diff = np.abs(d - target)
    if dist_scale > 1.0:
        diff = diff / float(dist_scale)
    cheap = base - 0.03 * diff + 0.1 * _jitter(key, xs, ys)
    if terrain is not None:
        cheap = cheap - 1.0 * np.clip(terrain.grads(xs, ys) - 0.3, 0.0, None)
    order = np.argsort(-cheap, kind="stable")[:top]
    full = cheap[order] - _flat_penalty(terrain, xs[order], ys[order], is_city)
    return int(order[int(np.argmax(full))])


def _candidates(geo, terrain, region, road_paths, river_paths, base_table):
    """(xs, ys, base, kind list) of the town / village candidates in `region`:
    bridges, harbours, junctions, road and river points, open ground."""
    xs_l, ys_l, kinds = [], [], []
    roads = [LineString([(float(a), float(b)) for a, b in p]) for p in road_paths or () if len(p) >= 2]
    rivers = [LineString([(float(a), float(b)) for a, b in p]) for p in river_paths or () if len(p) >= 2]
    if "bridge" in base_table:
        for rd in roads:
            for rv in rivers:
                try:
                    inter = rd.intersection(rv)
                except Exception:
                    continue
                for pt in getattr(inter, "geoms", [inter]):
                    if pt.geom_type == "Point":
                        xs_l.append(pt.x)
                        ys_l.append(pt.y)
                        kinds.append("bridge")
    if "junction" in base_table and len(roads) > 1:
        for i in range(len(roads)):
            for j in range(i + 1, len(roads)):
                try:
                    inter = roads[i].intersection(roads[j])
                except Exception:
                    continue
                for pt in getattr(inter, "geoms", [inter]):
                    if pt.geom_type == "Point":
                        xs_l.append(pt.x)
                        ys_l.append(pt.y)
                        kinds.append("junction")
    rx, ry, _ = _densify(road_paths)
    xs_l.extend(rx.tolist())
    ys_l.extend(ry.tolist())
    kinds.extend(["road"] * len(rx))
    vx, vy, _ = _densify(river_paths)
    xs_l.extend(vx.tolist())
    ys_l.extend(vy.tolist())
    kinds.extend(["river"] * len(vx))
    gx, gy = _grid(region, STEP)
    gk = ["open"] * len(gx)
    if terrain is not None and len(gx):
        wd = terrain.wdists(gx, gy)
        gk = ["harbour" if w <= SHORE_MAX else "open" for w in wd]
    xs = np.concatenate([np.array(xs_l, dtype=np.float64), gx])
    ys = np.concatenate([np.array(ys_l, dtype=np.float64), gy])
    kinds = kinds + gk
    if len(xs) == 0:
        return xs, ys, np.zeros(0), []
    shapely.prepare(region)
    inside = shapely.contains_xy(region, xs, ys)
    xs, ys = xs[inside], ys[inside]
    kinds = [k for k, ok in zip(kinds, inside) if ok]
    base = np.array([base_table.get(k, 0.0) for k in kinds], dtype=np.float64)
    return xs, ys, base, kinds


def _ring_region(geo, center, ring):
    dry = geo.dry_inner(0.0)
    if dry.is_empty:
        return dry
    ann = Point(center).buffer(ring[1], 32).difference(Point(center).buffer(ring[0], 32))
    return dry.intersection(ann)


# Typical sqrt(area) of a county on the default 100-county 1600x900 map
# (bug inbox 20261120-110038): in a low-county realm (e.g. 20 giant counties)
# `median_area` is itself ~5x larger so world-relative `area_factor` stays ~1.0.
# Comparing `geo.extent` against this baseline keeps default 100-county worlds
# unchanged while scaling rings, spacings and distance targets on giant counties.
REF_COUNTY_EXTENT = 75.0


def spatial_scale(geo, area_factor=1.0):
    """Linear scale (>= 1.0) for town/village rings, spacings and distance
    targets: combines within-world `area_factor` with `geo.extent / REF_COUNTY_EXTENT`."""
    rel = math.sqrt(max(0.0, float(area_factor)))
    ext = float(getattr(geo, "extent", 0.0) or 0.0) if geo is not None else 0.0
    abs_scale = (ext / REF_COUNTY_EXTENT) if ext > 0.0 else 1.0
    return max(1.0, rel, abs_scale)


# A second town keeps this far (map units) from the county's other
# settlements: a city's blob runs ~8 and a town's ~6, so the old 6.0 floor
# (siting.MIN_DIST) let them overlap in a small county (bug inbox 10-29).
SETTLEMENT_SPACING = 14.0


def site_town(geo, terrain, fort, key, road_paths, river_paths, occupied, forts, is_city,
              settlements=(), area_factor=1.0):
    """((x, y), kind) for the county's town, or (None, None) when the county has
    no dry ground anywhere near its castle (the caller falls back). An extra
    town passes `settlements` (the county's towns already sited): it keeps
    SETTLEMENT_SPACING from each (preferring SETTLEMENT_SPACING * scale on
    large counties), or is not sited at all."""
    scale = spatial_scale(geo, area_factor)
    ladder = (
        (TOWN_RING[0], TOWN_RING[1] * scale),
        (TOWN_RING[0], 35.0 * scale),
        (6.0, 60.0 * scale),
    )
    if settlements:
        spacings = (SETTLEMENT_SPACING * scale, SETTLEMENT_SPACING) if scale > 1.0 else (SETTLEMENT_SPACING,)
    else:
        spacings = (None,)
    for step_i, ring in enumerate(ladder):
        region = _ring_region(geo, fort, ring)
        if region.is_empty:
            continue
        xs, ys, base, kinds = _candidates(geo, terrain, region, road_paths, river_paths, KIND_BASE)
        if len(xs) == 0:
            continue
        ok_base = _min_dist(xs, ys, list(occupied)) >= siting.MIN_DIST
        ok_base &= _min_dist(xs, ys, list(forts)) >= ring[0]
        if step_i < 2:
            ok_base &= _band_ok(terrain, xs, ys)
        if not ok_base.any():
            continue
        s_dists = _min_dist(xs, ys, list(settlements)) if settlements else None
        for spacing in spacings:
            ok = ok_base if spacing is None else (ok_base & (s_dists >= spacing))
            if not ok.any():
                continue
            xs_ok, ys_ok, base_ok = xs[ok], ys[ok], base[ok]
            kinds_ok = [k for k, o in zip(kinds, ok) if o]
            i = _pick(xs_ok, ys_ok, base_ok, terrain, f"{key}|town",
                      15.0 * scale, fort, is_city, dist_scale=scale)
            if i is not None:
                return (float(xs_ok[i]), float(ys_ok[i])), kinds_ok[i]
    return None, None


def has_hill_ground(terrain, fort, has_mountain=False):
    """Whether the county's castle site stands on hill ground (the same
    relief8 >= HILLS_REL8 / hilltop check the siting and settings use on the
    heightfield, falling back to `has_mountain` when no heightfield exists)."""
    if terrain is None:
        return bool(has_mountain)
    from db.settlement_setting import HILLS_REL8
    rel8, hilltop = terrain.ground(float(fort[0]), float(fort[1]))
    return bool(rel8 >= HILLS_REL8 or hilltop)


def choose_seat_form(key, is_city, hill_ok):
    """Seeded choice of seat_form ('joined' | 'citadel' | 'separate') with its
    own label. On hill ground `SEAT_CITADEL_HILL` is 'citadel'; when hill
    ground is absent, that share stays with 'joined'."""
    u = siting.unit(f"{key}|seat_form")
    castle_town_share = (SEAT_JOINED_CITY if is_city else SEAT_JOINED) + SEAT_CITADEL
    if hill_ok:
        if u < castle_town_share - SEAT_CITADEL_HILL:
            return "joined"
        if u < castle_town_share:
            return "citadel"
    elif u < castle_town_share:
        return "joined"
    return "separate"


def site_seat_town(geo, terrain, fort, key, road_paths, river_paths, occupied, forts, is_city,
                   has_mountain=False, area_factor=1.0):
    """((x, y), site_kind, seat_form) for a county's seat town. Tries 'joined'
    or 'citadel' when `choose_seat_form` selects one, keeping the town inside
    the county's dry ground, on land in the coast band, >= MIN_DIST from every
    other occupied point, and >= TOWN_RING[0] from every other county's castle.
    Falls back to 'separate' (`site_town`) when no valid spot exists (or when
    `geo` is None), returning (None, None, 'separate') if `site_town` also
    finds no spot."""
    hill_ok = has_hill_ground(terrain, fort, has_mountain=has_mountain)
    wanted = choose_seat_form(key, is_city, hill_ok)
    if geo is not None and wanted in ("joined", "citadel"):
        dry = geo.dry_inner(0.0)
        if not dry.is_empty:
            from db.settlement_setting import map_radius
            rad_range = SEAT_JOINED_DIST if wanted == "joined" else SEAT_CITADEL_DIST
            rad_mult = 2.0 if is_city else 1.0
            mr_lo, mr_hi = (9.0, 13.5) if is_city else (5.25, 7.5)
            f0 = siting._between(rad_range, f"{key}|seat_fac")
            a0 = 2.0 * math.pi * siting.unit(f"{key}|seat_brg")
            step_a = 2.0 * math.pi / SEAT_BEARING_STEPS
            b_offsets = [0]
            half = SEAT_BEARING_STEPS // 2
            for k in range(1, half):
                b_offsets.append(k)
                b_offsets.append(-k)
            if SEAT_BEARING_STEPS % 2 == 0:
                b_offsets.append(half)
            angles = np.array([a0 + off * step_a for off in b_offsets], dtype=np.float64)
            radii = np.linspace(rad_range[0] * mr_lo, rad_range[1] * mr_hi, SEAT_RAD_STEPS)
            fx, fy = float(fort[0]), float(fort[1])
            ca = np.cos(angles)[:, None]
            sa = np.sin(angles)[:, None]
            xs = (fx + radii[None, :] * ca).ravel()
            ys = (fy + radii[None, :] * sa).ravel()
            shapely.prepare(dry)
            ok = shapely.contains_xy(dry, xs, ys)
            if terrain is not None:
                ok &= terrain.is_land(xs, ys) & _band_ok(terrain, xs, ys)
            other_occ = [p for p in occupied if math.hypot(p[0] - fx, p[1] - fy) > 1e-6]
            if other_occ:
                ok &= _min_dist(xs, ys, other_occ) >= siting.MIN_DIST
            other_forts = [f for f in forts if math.hypot(f[0] - fx, f[1] - fy) > 1e-6]
            if other_forts:
                ok &= _min_dist(xs, ys, other_forts) >= TOWN_RING[0]
            if ok.any():
                ok_grid = ok.reshape((len(angles), SEAT_RAD_STEPS))
                lo, hi = rad_range
                for b_i in range(len(angles)):
                    if not ok_grid[b_i].any():
                        continue
                    best_pt = None
                    best_err = None
                    base_idx = b_i * SEAT_RAD_STEPS
                    for r_i in np.nonzero(ok_grid[b_i])[0]:
                        cx = float(xs[base_idx + int(r_i)])
                        cy = float(ys[base_idx + int(r_i)])
                        mr = float(map_radius("Settlement", rad_mult, cx, cy))
                        if mr <= 0.0:
                            continue
                        d = math.hypot(cx - fx, cy - fy)
                        ratio = d / mr
                        d_r = round(d, 2)
                        mr_r = round(mr, 2)
                        ratio_r = (d_r / mr_r) if mr_r > 0.0 else ratio
                        if lo <= ratio <= hi and lo <= ratio_r <= hi:
                            err = abs(ratio - f0)
                            if best_err is None or err < best_err:
                                best_err = err
                                best_pt = (cx, cy)
                    if best_pt is not None:
                        return best_pt, wanted, wanted
    if geo is None:
        return None, None, "separate"
    pt, kind = site_town(geo, terrain, fort, key, road_paths, river_paths,
                         occupied, forts, is_city, area_factor=area_factor)
    return pt, kind, "separate"


def site_villages(geo, terrain, town, forts, key, n, road_paths, river_paths, occupied,
                  forest_pts=(), area_factor=1.0):
    """[((x, y), kind)] for up to `n` villages."""
    scale = spatial_scale(geo, area_factor)
    ring = (VILLAGE_RING[0], VILLAGE_RING[1] * scale)
    region = _ring_region(geo, town, ring)
    if region.is_empty:
        return []
    xs, ys, base, kinds = _candidates(geo, terrain, region, road_paths, river_paths, VILLAGE_BASE)
    if len(xs) == 0:
        return []
    ok = _min_dist(xs, ys, list(occupied)) >= siting.MIN_DIST
    ok &= _min_dist(xs, ys, list(forts)) >= VILLAGE_FORT_CLEAR
    ok &= _min_dist(xs, ys, list(forest_pts)) >= VILLAGE_FOREST_CLEAR
    ok &= _band_ok(terrain, xs, ys)
    xs, ys, base = xs[ok], ys[ok], base[ok]
    kinds = [k for k, o in zip(kinds, ok) if o]
    if scale > 1.0:
        spacings = tuple(sorted({s * scale for s in VILLAGE_SPACING} | set(VILLAGE_SPACING), reverse=True))
    else:
        spacings = VILLAGE_SPACING
    placed = []
    for v in range(n):
        got = None
        for spacing in spacings:
            m = _min_dist(xs, ys, [p for p, _k in placed]) >= spacing
            if not m.any():
                continue
            idx = np.nonzero(m)[0]
            i = _pick(xs[idx], ys[idx], base[idx], terrain, f"{key}|village{v}",
                      18.0 * scale, town, False, dist_scale=scale)
            if i is not None:
                j = int(idx[i])
                got = ((float(xs[j]), float(ys[j])), kinds[j])
                break
        if got is None:
            break
        placed.append(got)
    return placed


def shore_points(geo, terrain, step=STEP):
    """[(x, y)] on the TRUE shore inside the county's dry ground: the
    heightfield's water within SHORE_MAX (with no heightfield, 2.7-3.7 from the
    county's water-facing edge). Replaces poi_generator's old `coast_coords`."""
    dry = geo.dry_inner(0.0)
    xs, ys = _grid(dry, step)
    if len(xs) == 0:
        return []
    if terrain is not None:
        ok = terrain.wdists(xs, ys) <= SHORE_MAX
    else:
        wd = _wet_dists(geo, xs, ys)
        ok = (wd >= siting.COAST_INSET[0]) & (wd <= siting.COAST_INSET[1])
    return list(zip(xs[ok].tolist(), ys[ok].tolist()))
