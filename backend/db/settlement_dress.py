"""SETTLEMENT DRESS and CASTLE SURROUND (PLAN_WILD W2s, 2026-11-17): additive serve-time data, never a re-plan.

surround(hf): the served S x S ground kept EXACTLY (every sample inside the square is the served sample), the
land beyond it run on from the square's edge (nearest-edge extension, smoothed outward over a 16 m feather as
castle_site.natural_ground's L3 does) and then drawn onto the plane fitted to the square's outer band, so the
ground reaches the horizon with no seam. castle_site._plan is NOT re-run over a larger window (every stage
scales with size; W0 read R-d). Pure numpy: it reads a heightmap and returns a new array.

dress(...): {biome, cover, snow_line, far {y0, grad}, silhouettes} from wild_map's own COVER table and
_silhouettes (imported, not copied). Reads only; writes nothing; its one query is _silhouettes' own ORDER BY'd
county read.
"""
import json
import math
import os

import numpy as np
from scipy import ndimage

from db import wild_map

SURROUND_SIDE = 640         # m, the surround's span
SURROUND_CELL = 2.0         # m per sample
FEATHER_M = 16.0            # the smoothing band just outside the served square
FAR_FADE_M = 80.0           # then the fade onto the far plane
BAND_M = 60.0               # the square's outer band the far plane is fitted to


def surround_frame(S):
    """(ox, n): the surround's first sample in the square's own metres (an integer, so its samples fall on the
    served grid's own points), and its sample count per side."""
    n = int(SURROUND_SIDE / SURROUND_CELL)
    return int(round(S / 2.0 - SURROUND_SIDE / 2.0)), n


def far_plane(hf):
    """(y0, gx, gz): the plane y0 + gx * i + gz * j fitted to the outer BAND_M of the S x S square, i and j its
    column and row in metres. The far land's level and fall."""
    S = hf.shape[0]
    I, J = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
    edge = (np.minimum.reduce([I, J, S - 1 - I, S - 1 - J]) <= BAND_M)
    A = np.stack([np.ones(int(edge.sum())), I[edge], J[edge]], axis=1)
    coef, *_r = np.linalg.lstsq(A, np.asarray(hf, dtype=np.float64)[edge], rcond=None)
    return float(coef[0]), float(coef[1]), float(coef[2])


def surround(hf):
    """The served square's ground inside a SURROUND_SIDE metre map at SURROUND_CELL m, row-major float32 (x east =
    column, z south = row), centred on the square's centre. Inside the square the served ground, exact."""
    hf = np.asarray(hf, dtype=np.float32)
    S = hf.shape[0]
    ox, n = surround_frame(S)
    ax = ox + SURROUND_CELL * np.arange(n, dtype=float)
    X, Z = np.meshgrid(ax, ax)
    ext = ndimage.map_coordinates(hf, [Z, X], order=1, mode="nearest").astype(np.float64)
    past = np.hypot(np.maximum.reduce([np.zeros_like(X), -X, X - (S - 1)]),
                    np.maximum.reduce([np.zeros_like(Z), -Z, Z - (S - 1)]))
    smooth = ndimage.gaussian_filter(ext, 8.0 / SURROUND_CELL)
    w1 = np.clip(past / FEATHER_M, 0.0, 1.0)
    out = ext * (1.0 - w1) + smooth * w1
    y0, gx, gz = far_plane(hf)
    plane = y0 + gx * X + gz * Z
    w2 = np.clip((past - FEATHER_M) / FAR_FADE_M, 0.0, 1.0)
    out = out * (1.0 - w2) + plane * w2
    return out.astype(np.float32)


# (PLAN_CT2 R1) A lone castle's river on its scene: its channel as town_plan.heightfield cuts it (bed RIVER_BED_M under
# the water, the lip RIVER_LIP_M over it), the banks run back to the land over RIVER_BANK_M; past the plan's own course
# the line runs straight on to the surround's rim, its water RIVER_DROP_M under the land there (town_plan's rule)
RIVER_V = 1
RIVER_BED_M = 1.6
RIVER_LIP_M = 0.5
RIVER_BANK_M = 10.0
RIVER_DROP_M = 2.0
RIVER_STEP_M = 4.0
RIVER_EASE_M = 40.0
RIVER_LIFT_M = 8.0


def fort_source(blob):
    """(setting, joint) from a fort's blob, as castle_plan.site_source reads them (no query)."""
    blob = blob if isinstance(blob, dict) else {}
    st = blob.get("setting")
    return (st if isinstance(st, dict) else None), (blob.get("town_joint") or blob.get("town_fit_pre"))


def castle_river(fort_id, setting, plan, joint=None):
    """(R1) A LONE castle's river in its grounds' frame (x east = column, z south = row, metres), or None:
    {line, width, levels (one per vertex: the water's surface), flow [x, z]}, read off the very plan its scene ground
    was cut from (natural_ground's two lone branches: the site window's plan, or its own square's, by the same shift).
    A town castle's river is its town's (a joint centre or a ground packet: None). Cached plans are only read."""
    from db import castle_site
    from db import town_plan as tp
    st = (plan or {}).get("site") or {}
    if (not isinstance(setting, dict) or not st or st.get("ground") or not (st.get("reading") or {}).get("river")
            or (isinstance(joint, dict) and joint.get("centre"))):
        return None
    sh = np.array([float(v) for v in (st.get("shift") or [0.0, 0.0])])
    if st.get("window"):
        P = castle_site._wplan(str(fort_id), setting)
        off = sh - np.array([float(v) for v in st["window"]["origin"]])
    else:
        P = castle_site._plan(str(fort_id), setting, int(round(float(plan["grounds_size"]))))
        off = sh if np.abs(sh).max() > 3.0 else np.zeros(2)     # (natural_ground: a shift under 3 m is not applied)
    rv = P.river
    if not rv or "levels" not in rv or len(rv["line"]) < 2:
        return None
    return {"line": (np.asarray(rv["line"], dtype=float) + off).tolist(), "width": float(rv["W"]),
            "levels": [float(v) for v in rv["levels"]], "flow": [float(v) for v in tp._u(float(rv["flow"]))]}


def _river_run(rv, base, ox, S):
    """The river line run on, straight, from both ends to the surround's rim (every RIVER_STEP_M), and its levels: the
    plan's inside the served square (its ground holds that channel); outside it, where the surround's ground is not the
    plan's, RIVER_DROP_M under the LOWER of the land at the line and at its two banks (a cross-fall leaves a bank),
    eased in from the square's edge over RIVER_EASE_M; past the square downstream the water never rises."""
    line, lev = np.asarray(rv["line"], dtype=float), np.asarray(rv["levels"], dtype=float)
    lo, hi = ox - 2.0 * SURROUND_CELL, ox + SURROUND_SIDE + 2.0 * SURROUND_CELL
    inside = lambda q: lo <= q[0] <= hi and lo <= q[1] <= hi  # noqa: E731

    def ends(p, back):
        t = (p - back) / (np.hypot(*(p - back)) or 1.0)
        out, k = [], 1
        while inside(p + t * RIVER_STEP_M * k) and k < 400:
            out.append(p + t * RIVER_STEP_M * k)
            k += 1
        return np.array(out).reshape(-1, 2)

    def back_of(i, step):
        j = i
        while 0 <= j + step < len(line) and np.hypot(*(line[j] - line[i])) < 10.0:
            j += step
        return line[j]

    keep = np.array([inside(q) for q in line])
    qu, qd = ends(line[0], back_of(0, 1)), ends(line[-1], back_of(len(line) - 1, -1))
    run = np.concatenate([qu[::-1], line[keep], qd])
    lv = np.concatenate([np.full(len(qu), lev[0]), lev[keep], np.full(len(qd), lev[-1])])
    t = np.gradient(run, axis=0)
    t = t / np.maximum(1e-9, np.hypot(t[:, 0], t[:, 1]))[:, None]
    nrm = np.stack([-t[:, 1], t[:, 0]], axis=1) * (float(rv["width"]) / 2.0 + 3.0)
    g = np.min([ndimage.map_coordinates(base, [(q[:, 1] - ox) / SURROUND_CELL, (q[:, 0] - ox) / SURROUND_CELL],
                                        order=1, mode="nearest") for q in (run, run + nrm, run - nrm)], axis=0)
    want = ndimage.uniform_filter1d(g, 7, mode="nearest") - RIVER_DROP_M
    past = np.max([np.zeros(len(run)), -run[:, 0], run[:, 0] - (S - 1), -run[:, 1], run[:, 1] - (S - 1)], axis=0)
    w = np.clip(past / RIVER_EASE_M, 0.0, 1.0)
    out = lv * (1.0 - w) + want * w
    ins = np.where(past <= 0.0)[0]
    if len(ins):
        out[ins[-1]:] = np.minimum.accumulate(out[ins[-1]:])
    return run, out


def carve_river(sur, S, rv, run=True):
    """The surround with the river's channel cut into it OUTSIDE the served square (inside, the served ground already
    holds the site's channel). The land is cut, and raised only to the banks' lip where it lies under the water (the
    square's own channel bed run out past its edge, a cross-fall's low side), eased up over the first RIVER_LIFT_M out.
    -> (surround, the run line, its levels). run=False: rv is river_cached's record, already run (as served)."""
    from shapely import contains_xy, distance, line_locate_point, points
    from shapely.geometry import LineString
    ox, n = surround_frame(S)
    line, lev = (_river_run(rv, np.asarray(sur, dtype=np.float64), ox, S) if run
                 else (np.asarray(rv["line"], dtype=float), np.asarray(rv["levels"], dtype=float)))
    ln = LineString(line)
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))])
    ax = ox + SURROUND_CELL * np.arange(n, dtype=float)
    X, Z = np.meshgrid(ax, ax)
    out = np.asarray(sur, dtype=np.float64).copy()
    half = float(rv["width"]) / 2.0
    near = ((X < 0) | (Z < 0) | (X > S - 1) | (Z > S - 1)) & contains_xy(ln.buffer(half + RIVER_BANK_M), X, Z)
    if near.any():
        pts = points(X[near], Z[near])
        d = distance(pts, ln)
        lv = np.interp(line_locate_point(ln, pts), cum, lev)
        g, lip = out[near], lv + RIVER_LIP_M
        t = np.clip((d - (half - 2.0)) / 2.0, 0.0, 1.0)
        s = np.clip((d - half) / RIVER_BANK_M, 0.0, 1.0)
        s = s * s * (3.0 - 2.0 * s)
        prof = np.where(d < half, (lv - RIVER_BED_M) * (1.0 - t) + lip * t, lip + (g - lip) * s)
        past = np.max([-X[near], X[near] - (S - 1), -Z[near], Z[near] - (S - 1)], axis=0)
        cut = np.minimum(g, prof)
        out[near] = np.where(d < half, cut, cut + (prof - cut) * np.clip(past / RIVER_LIFT_M, 0.0, 1.0))
    return out.astype(np.float32), line, lev


def river_cached(fort_id, setting, plan, joint, heightmap_path, out_path):
    """(R1) castle_river for the served dress, cached beside the grounds heightmap (keyed by that file, as the
    surround is: a regenerated ground remakes it), its line and levels the RUN to the surround's rim. None: no river."""
    st = os.stat(heightmap_path)
    src = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "v": RIVER_V,
           "j": bool(isinstance(joint, dict) and joint.get("centre"))}      # (L3) a flipped effective joint remakes it
    try:
        with open(out_path, "r", encoding="utf-8") as fh:
            got = json.load(fh)
        if got.get("src") == src:
            return got.get("river")
    except (OSError, ValueError):
        pass
    S = int((st.st_size // 4) ** 0.5)
    rv = castle_river(fort_id, setting, plan, joint)
    if rv is not None:
        hf = np.fromfile(heightmap_path, dtype=np.float32).reshape(S, S)
        line, lev = _river_run(rv, surround(hf).astype(np.float64), surround_frame(S)[0], S)
        rv = {"line": [[round(float(x), 2), round(float(z), 2)] for x, z in line], "width": round(rv["width"], 2),
              "levels": [round(float(v), 2) for v in lev], "flow": [round(v, 4) for v in rv["flow"]],
              "level": round(float(np.mean(rv["levels"])), 2)}
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"src": src, "river": rv}, fh)
    os.replace(tmp, out_path)
    return rv


def surround_cached(heightmap_path, out_path, river=None):
    """Path of the surround for a grounds heightmap file: computed on first ask and cached beside it (+ a .json
    meta naming the source it was made from, so a regenerated ground remakes it). Never touches the heightmap.
    `river`: (R1) river_cached's record, its channel carved past the square (it joins the source key)."""
    st = os.stat(heightmap_path)
    meta_path = out_path + ".json"
    src = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    if river:
        src["river"] = RIVER_V
    try:
        with open(meta_path, "r", encoding="utf-8") as fh:
            if json.load(fh).get("src") == src and os.path.exists(out_path):
                return out_path
    except (OSError, ValueError):
        pass
    S = int((st.st_size // 4) ** 0.5)
    hf = np.fromfile(heightmap_path, dtype=np.float32).reshape(S, S)
    ox, n = surround_frame(S)
    meta = {"side": n, "cell": SURROUND_CELL, "origin": [ox, ox], "span_m": SURROUND_SIDE, "src": src}
    sur = surround(hf) if not river else carve_river(surround(hf), S, river, run=False)[0]
    for p, data in ((out_path, sur.tobytes()), (meta_path, json.dumps(meta).encode("utf-8"))):
        tmp = p + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
    return out_path


# (PLAN_CT2 R2) A lone castle's woods in the surround, as wild_map's POI stands (species by biome, density by the
# setting's woods octants): open ground for a field of fire round the castle (WOOD_OPEN_M past its curtain's reach),
# then fields with the odd copse, then woods. Most lords' land has no forest in the atlas (woods 0 for 93 of 111
# fixture forts), so WOOD_FLOOR is the woodland every lordship keeps (copses, a home wood); the octants thicken it.
WOOD_STEP_M = 28.0
WOOD_OPEN_M = 80.0
WOOD_FIELDS_M = 70.0
WOOD_FLOOR = {"Plains": 0.3, "Hills": 0.36}
WOOD_MAX = 200
HEDGE_CELL_M = 85.0         # (R4) a field's mean span (40-140 m: merged, split)
HEDGE_STEP_M = 4.0          # (R4) a hedge line's vertex spacing
HEDGE_FRAGS = 3             # (R7) short hedge fragments by the king's road at most (the other shrubs dotted)


def _seg_dist(px, pz, segs):
    """Distance from (px, pz) to the nearest of segs [(ax, az, bx, bz)], or inf."""
    best = math.inf
    for ax, az, bx, bz in segs:
        dx, dz = bx - ax, bz - az
        t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / (dx * dx + dz * dz or 1.0)))
        best = min(best, math.hypot(px - ax - dx * t, pz - az - dz * t))
    return best


def _edge_ends(roads, S):
    """The king's road's ends on the square's edge: [(end, the point before it)] (as the client's waysOf finds them)."""
    out = []
    for rd in roads or []:
        if rd.get("type") != "kings_road":
            continue
        a, b = (float(rd["x1"]), float(rd["z1"])), (float(rd["x2"]), float(rd["z2"]))
        out += [(p, q) for p, q in ((a, b), (b, a)) if min(p[0], p[1], S - p[0], S - p[1]) < 3.0]
    return out


# (PLAN_CT2 R4) The king's road beyond a lone castle's square: ROUTED over the surround, not ruled straight to the rim
# (the user, round 7: "a ruler-straight painted strip"). wild_map's POI router (_dijkstra, its 4 m grid and slope cost);
# the river dear but crossable (a ford); a keyed noise of dear ground so the road bends round it on the flat.
KR_V = 1
KR_BEAR_DEG = 40.0          # the rim it may reach: within this of the road's own bearing at the square's edge
KR_LEAD_M = 14.0            # run on straight from the edge first (the road leaves the square as it came)


def kings_run(sid, side, roads, sur, river=None):
    """(R4) [{"from": [x, z] (the road's end on the square's edge), "pts": [[x, z], ...] (from that end to ~4 m inside
    the surround's rim)}] in the grounds' frame, one per end of the king's road on the edge; [] when none routes.
    `side` the served heightmap's side, `sur` its surround (as served, the river's channel cut). Pure."""
    S = float(side - 1)
    ox, n2 = surround_frame(side)
    g = np.asarray(sur, dtype=np.float64)[::2, ::2]          # the router's 4 m grid (wild_map.GRID)
    n = g.shape[0]
    ax = ox + wild_map.GRID * np.arange(n)
    X, Z = np.meshgrid(ax, ax)
    blocked = (X > -4.0) & (Z > -4.0) & (X < S + 4.0) & (Z < S + 4.0)
    rng = wild_map._rng(f"{sid}|kings_run")
    extra = 22.0 * np.clip(ndimage.zoom(rng.random((14, 14)), n / 14.0, order=3)[:n, :n], 0.0, 1.0)
    rl = (river or {}).get("line") or []
    if len(rl) > 1:
        from shapely import distance, points
        from shapely.geometry import LineString
        d = distance(points(X.ravel(), Z.ravel()), LineString(rl)).reshape(n, n)
        extra += np.where(d < float(river.get("width") or 8.0) / 2.0 + 3.0, 60.0, 0.0)
    rim = np.zeros((n, n), bool)
    rim[1, 1:-1] = rim[-2, 1:-1] = rim[1:-1, 1] = rim[1:-1, -2] = True
    out = []
    for p, q in _edge_ends(roads, S):
        t = np.array(p) - np.array(q)
        t /= np.hypot(*t) or 1.0
        s = np.array(p) + t * KR_LEAD_M
        cs = (int(round((s[1] - ox) / wild_map.GRID)), int(round((s[0] - ox) / wild_map.GRID)))
        if not (0 <= cs[0] < n and 0 <= cs[1] < n):
            continue
        cosang = ((X - s[0]) * t[0] + (Z - s[1]) * t[1]) / np.maximum(1e-6, np.hypot(X - s[0], Z - s[1]))
        goal = rim & (cosang > math.cos(math.radians(KR_BEAR_DEG)))
        bl = blocked.copy()
        bl[cs] = False
        path = wild_map._dijkstra(g, bl, extra, cs, goal) if goal.any() else None
        if not path:
            continue
        pts = [tuple(p), tuple(s)] + [(float(ax[b]), float(ax[a])) for a, b in path[1:]]
        pts = wild_map._wander(wild_map._chaikin(wild_map._simplify(pts, 3.0), 3), f"{sid}|kr{len(out)}", 5.0, 70.0)
        out.append({"from": [round(p[0], 2), round(p[1], 2)], "pts": [[round(x, 2), round(z, 2)] for x, z in pts]})
    return out


def kings_cached(sid, roads, heightmap_path, sur_path, river, out_path):
    """(R4) kings_run for the served dress, cached beside the grounds heightmap (keyed by it and the road's ends)."""
    st = os.stat(heightmap_path)
    S = int((st.st_size // 4) ** 0.5)
    src = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "v": KR_V, "ends": [list(p) for p, _q in _edge_ends(roads, S - 1)],
           "river": bool(river)}
    try:
        with open(out_path, "r", encoding="utf-8") as fh:
            got = json.load(fh)
        if got.get("src") == json.loads(json.dumps(src)):
            return got.get("runs")
    except (OSError, ValueError):
        pass
    n = surround_frame(S)[1]
    runs = kings_run(sid, S, roads, np.fromfile(sur_path, dtype=np.float32).reshape(n, n), river)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"src": src, "runs": runs}, fh)
    os.replace(tmp, out_path)
    return runs


def castle_stands(sid, setting, S, roads, river=None, biome="Plains", joint=None, runs=None, hedges=None):
    """(R2) WildStand records ({species, x, z, r, density}, the grounds' frame) for the surround OUTSIDE the S x S
    square, seeded by the castle's id. Off the king's road (R4: its routed `runs` past the square; without them run
    straight on from the square's edge, as the client's waysOf runs it), off the river (R1's run line) and the square
    (its moat inside it). `hedges`: a list the fields' hedge lines are added to (R4). A town castle: [] (its land is
    its town's). Pure: reads no file, writes nothing."""
    if isinstance(joint, dict) and joint.get("centre"):
        return []
    S = float(S)
    c, half = S / 2.0, SURROUND_SIDE / 2.0
    segs = []
    runs = runs or []
    for r_ in runs:
        segs += [(*a, *b) for a, b in zip(r_["pts"][:-1], r_["pts"][1:])]
    for rd in roads or []:
        if rd.get("type") != "kings_road":
            continue
        a, b = (float(rd["x1"]), float(rd["z1"])), (float(rd["x2"]), float(rd["z2"]))
        segs.append((*a, *b))
        for p, q in ((a, b), (b, a)):
            if min(p[0], p[1], S - p[0], S - p[1]) < 3.0 and not any(math.dist(p, r_["from"]) < 1.0 for r_ in runs):
                l = math.hypot(p[0] - q[0], p[1] - q[1]) or 1.0
                segs.append((*p, p[0] + (p[0] - q[0]) / l * 2 * half, p[1] + (p[1] - q[1]) / l * 2 * half))
    rl = (river or {}).get("line") or []
    rsegs = [(*rl[i], *rl[i + 1]) for i in range(len(rl) - 1)]
    rhw = float((river or {}).get("width") or 0.0) / 2.0
    r_open = max(c + 20.0, 0.35 * S + WOOD_OPEN_M)

    def out_of(u, v, x, z):
        d = math.hypot(u, v)
        edge = max(-x, -z, x - S, z - S)      # metres outside the square (Chebyshev); < 0 inside
        return None if d < r_open or edge < 25.0 else (d, r_open)

    def room(x, z):
        return min(max(-x, -z, x - S, z - S) - 20.0, _seg_dist(x, z, segs) - 5.4 / 2.0 - 3.0, _seg_dist(x, z, rsegs) - rhw - 6.0)

    def band(u, v, x, z, r):
        # (the woods' own clearances: the square 20 m, the king's road 5.7 m, the river 6 m past its bank)
        return (r_open < math.hypot(u, v) < r_open + WOOD_FIELDS_M + 40.0 and abs(u) <= half - 4 and abs(v) <= half - 4
                and not (max(-x, -z, x - S, z - S) < 20.0 + r or _seg_dist(x, z, segs) < 5.7 + r or _seg_dist(x, z, rsegs) < rhw + 6.0 + r))
    follow = [(r_["pts"], 9.0, "hedge") for r_ in runs] + ([(rl, rhw + 10.0, "trees")] if len(rl) > 1 else [])
    return _lordship(f"{sid}|castle_woods", setting, c, half, biome, out_of, room, band, segs, WOOD_FIELDS_M, WOOD_MAX,
                     follow=follow, hedges=hedges)


# A crown's spacing in a stand, metres (the client's natureTrees SPECIES_WIDTH x the mean of SPECIES_HEIGHT, as
# stands.ts spaces them): how many trees a stand comes to.
CROWN_M = {"oak": 13.6, "lime": 10.2, "birch": 6.3, "pine": 8.3, "spruce": 7.2, "fir": 7.6}


def _trees_in(s):
    """About how many trees the renderer stands in stand `s` (stands.ts: its spacing, its ragged edge, its thinning)."""
    sp = max(1.6, CROWN_M.get(s["species"], 10.0) * (1.3 - 0.62 * s["density"]))
    return math.pi * (0.82 * s["r"]) ** 2 * (0.55 + 0.45 * s["density"]) / (sp * sp)


def _lordship(key, setting, c, half, biome, out_of, room, band, segs, fields_m, cap, budget=None, follow=(), hedges=None,
              rim=None, ridge_max=None):
    """(R2; T5b generalised for towns) A lordship's land on a (2 half) square about (c, c): candidates every WOOD_STEP_M;
    out_of(u, v, x, z) -> None (no stand here) or (d, r0): fields from r0 to r0 + fields_m, woods growing past them;
    room(x, z) the largest radius a stand may take there; band(u, v, x, z, r) whether a hedge stand may stand there.
    Over `cap` stands (or `budget` trees) the copses stay, then the biggest woods. `rim(x, z)` (a town: metres to its
    map's rim) - (R7, the user: "if in a forest, lets have the trees go off into the distance too") a wooded setting's
    woods thicken toward the rim by its woods' density, its budget grows with it and the rim's stands are culled last:
    the woods run on to the map's edge, where the far ring's treeline (wild index.ts farAttrs) reads them."""
    w = (setting or {}).get("woods") if isinstance((setting or {}).get("woods"), dict) else {}
    octs = w.get("by_octant") if isinstance(w.get("by_octant"), list) and len(w.get("by_octant")) == 8 else [0.0] * 8
    floor = WOOD_FLOOR.get(biome, 0.22)
    wd = max(0.0, min(1.0, float(w.get("density") or 0.0))) if rim is not None else 0.0
    if budget is not None:
        budget *= 1.0 + 0.5 * wd
    octs = [floor + (1.0 - floor) * max(0.0, min(1.0, float(o))) for o in octs]
    rng = wild_map._rng(key)
    field = 0.5 + 0.5 * wild_map._noise2(key, 150.0)
    # (the noise's 600 m grid over a town wider than the castle's surround: stretched, never clamped flat past 300 m;
    # the surround's own outer 20 m is clamped, where no stand stands)
    kn = min(1.0, SURROUND_SIDE / (2.0 * half))
    table = wild_map.SPECIES.get(biome, wild_map.SPECIES["Plains"])
    trees = tuple(t for t in table if t[0] not in ("bush", "dead"))     # (a wood of snags or scrub reads as clutter)
    n = int(2 * half / WOOD_STEP_M) + 1
    cand = rng.random((n, n, 6))
    out = []
    for a in range(n):
        for b in range(n):
            u = -half + (b + cand[a, b, 0]) * WOOD_STEP_M
            v = -half + (a + cand[a, b, 1]) * WOOD_STEP_M
            x, z = c + u, c + v
            o = out_of(u, v, x, z)
            if o is None:
                continue
            d, r_open = o
            k = wild_map._bearing(u, v) / 45.0
            k0, fr = int(math.floor(k)) % 8, k - math.floor(k)
            dens = octs[k0] * (1.0 - fr) + octs[(k0 + 1) % 8] * fr
            fields = d < r_open + fields_m     # (then the woods, their stands growing over 80 m)
            zone = float(wild_map._smooth(r_open + fields_m, r_open + fields_m + 80.0, d))
            f = field[int(min(599, max(0, v * kn + 300))), int(min(599, max(0, u * kn + 300)))]
            edge = float(wild_map._smooth(120.0, 30.0, rim(x, z))) * wd if wd > 0.0 and not fields else 0.0
            dens += (1.0 - dens) * edge
            # the fields: a copse here and there (scattered); the woods: clumped by the noise, by the octant's density
            if (cand[a, b, 5] >= 0.6 * dens) if fields else (f >= min(0.95, dens * 1.7)):
                continue
            # (the woods' stands big and overlapping: a wood is a mass, not a scatter of clumps)
            r = (6.0 + 6.0 * cand[a, b, 2]) if fields else (18.0 + 22.0 * cand[a, b, 2]) * (0.7 + 0.3 * zone)
            r = min(r, room(x, z))
            if r < 5.0:
                continue
            # (a copse is trees, its rim the thorn the renderer gives every stand's margin; a lone bush stand read as a blot)
            sp = wild_map._pick(trees, cand[a, b, 3])
            dn = (0.65 + 0.25 * cand[a, b, 4]) if fields else 0.65 + 0.3 * min(1.0, dens + 0.3) * (0.5 + 0.5 * cand[a, b, 4])
            out.append({"species": sp, "x": round(x, 2), "z": round(z, 2), "r": round(r, 1), "density": round(dn, 2),
                        "_rank": 1e9 if fields else r + 100.0 * edge})
    if budget is not None:
        # (T5b) a town's woods to a budget of TREES, not stands: a hills wood of birch and pine is five times an oak
        # wood's trees on the same ground (a 1.5 km town drew 18000 of them)
        order, tot, cap = sorted(range(len(out)), key=lambda i: -out[i]["_rank"]), 0.0, 0
        for i in order:
            tot += _trees_in(out[i])
            if tot > budget:
                break
            cap += 1
    if len(out) > cap:
        # (the copses stay, then the biggest woods: a random cull thinned a thick wood back to an open one's cover)
        keep = set(sorted(range(len(out)), key=lambda i: -out[i]["_rank"])[:cap])
        out = [s for i, s in enumerate(out) if i in keep]
    woods = [(s["x"], s["z"], s["r"]) for s in out if s["_rank"] < 1e9]
    return [{k: v for k, v in s.items() if k != "_rank"} for s in out] + _hedges(rng, c, half, segs, band, woods, follow, hedges,
                                                                                 ridge_max)


def _hedges(rng, c, half, segs, band, woods=(), follow=(), lines=None, ridge_max=None):
    """(R7; R4's bowed hedge lines replaced: the user, 11-18, "The lines of shrubs still seem a little odd. Maybe just
    dot them around.") Shrubs DOTTED over the farmland, never a drawn line. R4's field edges (a jittered Voronoi of
    field seeds, the fields long along the king's road) stay only as a hint: a few of them carry shrubs scattered
    loosely along them (12-45 m apart, a few metres either side), and more are dotted over the open fields at random.
    Each dot is a lone bush, a clump of 3-8, a bramble or thorn patch, or a lone field tree (oak, now and then lime or
    birch). `follow` [(line, offset, kind)]: the king's road's verge is dotted the same way, with at most HEDGE_FRAGS
    short hedge fragments by it; the river's bank a loose run of clumps and trees. None within a wood's reach, every
    one where `band` allows it (the square, the road, the river). The clumps go to `lines` as ONE-vertex entries
    ({pts: [[x, z]], w: [r], n, k}: the client scatters n bushes within r, "bramble" low and dense); a fragment as R4's
    line ({pts, w}); the trees are returned as stands."""
    from scipy.spatial import Voronoi
    if segs:
        ax_, az_, bx_, bz_ = segs[0]
        ang = math.atan2(bz_ - az_, bx_ - ax_)
    else:
        ang = float(rng.random()) * math.pi
    ca, sa = math.cos(ang), math.sin(ang)
    m = int(half * 1.25 // HEDGE_CELL_M) + 1
    seeds = []
    for i in range(-m, m + 1):
        for j in range(-m, m + 1):
            r = rng.random(5)
            if r[0] < 0.2:
                continue
            lu, lv = (i + 0.8 * (r[1] - 0.5)) * HEDGE_CELL_M * 1.3, (j + 0.8 * (r[2] - 0.5)) * HEDGE_CELL_M * 0.8
            seeds.append((lu * ca - lv * sa, lu * sa + lv * ca))
            if r[3] < 0.3:
                a_ = r[4] * 2 * math.pi
                seeds.append((seeds[-1][0] + 30 * math.cos(a_), seeds[-1][1] + 30 * math.sin(a_)))
    W = np.array(woods, float).reshape(-1, 3)
    W = W[W[:, 2] >= 14.0]
    out, lines = [], (lines if lines is not None else [])
    frags = [0]

    def clear_of_woods(x, z, r):
        return not len(W) or float((np.hypot(x - W[:, 0], z - W[:, 1]) - W[:, 2]).min()) > 6.0 + r

    def dot(x, z, trees=0.25):
        """One dot at (x, z): a field tree, a lone bush, a clump or a bramble patch (refused where it may not stand)."""
        roll = float(rng.random())
        if roll < trees:
            if band(x - c, z - c, x, z, 3.5) and clear_of_woods(x, z, 3.5):
                q = float(rng.random())
                out.append({"species": "oak" if q < 0.7 else ("lime" if q < 0.85 else "birch"),
                            "x": round(x, 2), "z": round(z, 2), "r": 3.5, "density": 0.95})
            return
        if roll < trees + (1.0 - trees) * 0.35:
            n, r, k = 1, 0.8, "bush"
        elif roll < trees + (1.0 - trees) * 0.8:
            n = int(rng.integers(3, 9))
            r, k = (1.0 + 0.35 * n) * float(rng.uniform(0.8, 1.2)), "bush"
        else:
            n = int(rng.integers(6, 13))
            r, k = float(rng.uniform(2.5, 4.5)), "bramble"
        if band(x - c, z - c, x, z, r + 0.5) and clear_of_woods(x, z, r):
            lines.append({"pts": [[round(x, 2), round(z, 2)]], "w": [round(r, 2)], "n": n, "k": k})

    def frag(P, s, at):
        """A short hedge fragment (12-30 m) from `at` metres along P (world): every vertex where the band allows it."""
        t = np.arange(at, min(at + float(rng.uniform(12.0, 30.0)), s[-1]) + 1e-6, HEDGE_STEP_M)
        if len(t) < 3:
            return False
        x, z = np.interp(t, s, P[:, 0]), np.interp(t, s, P[:, 1])
        u = np.linspace(0.0, 1.0, len(t))
        wid = 0.9 + 1.4 * np.interp(u, [0.0, 0.5, 1.0], rng.random(3))
        wid *= np.minimum(1.0, 0.4 + 2.5 * np.minimum(u, 1.0 - u))         # (its ends thin out: no blunt block)
        if not all(band(x[k] - c, z[k] - c, x[k], z[k], wid[k] / 2.0 + 0.5) and clear_of_woods(x[k], z[k], 1.0)
                   for k in range(len(t))):
            return False
        lines.append({"pts": [[round(float(a), 2), round(float(b), 2)] for a, b in zip(x, z)],
                      "w": [round(float(v), 2) for v in wid]})
        frags[0] += 1
        return True

    def dots_along(P, gap, jit, trees=0.25, fragments=False):
        """Dots along polyline P (n x 2, world): `gap` (lo, hi) metres apart, about `jit` metres off it either side."""
        if len(P) < 2:
            return
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        at = float(rng.uniform(0.0, gap[1]))
        while at < s[-1]:
            if fragments and frags[0] < HEDGE_FRAGS and rng.random() < 0.12 and frag(P, s, at):
                at += 30.0 + float(rng.uniform(*gap))
                continue
            k = min(len(P) - 2, max(0, int(np.searchsorted(s, at, side="right")) - 1))
            tx, tz = P[k + 1] - P[k]
            l_ = math.hypot(tx, tz) or 1.0
            o = float(rng.normal()) * jit
            dot(float(np.interp(at, s, P[:, 0])) - tz / l_ * o, float(np.interp(at, s, P[:, 1])) + tx / l_ * o, trees)
            at += float(rng.uniform(*gap))

    if len(seeds) > 3:
        vor = Voronoi(np.array(seeds))
        for i0, i1 in vor.ridge_vertices:
            if i0 < 0 or i1 < 0:
                continue
            p, q = vor.vertices[i0], vor.vertices[i1]
            L = float(np.hypot(*(q - p)))
            if L < 12.0 or min(abs(p).max(), abs(q).max()) > half:
                continue
            if ridge_max is not None and L > ridge_max:
                continue        # (an estate's: a ridge to a far-off Voronoi vertex, km long, dotted 1 m at a time - 2 min)
            if rng.random() < 0.45:
                continue                       # (most field edges stay open: the dots only HINT at the fields)
            n = max(3, int(L / HEDGE_STEP_M) + 1)
            t = np.linspace(0.0, 1.0, n)
            nrm = np.array([-(q - p)[1], (q - p)[0]]) / L
            off = float(np.clip(rng.normal() * 0.08, -0.15, 0.15)) * L * np.sin(np.pi * t)
            dots_along(p + (q - p) * t[:, None] + nrm * off[:, None] + c, (10.0, 38.0), 3.0)
    # the open farmland: a dot here and there at random, off any edge
    g = 40.0
    k_ = int(half // g)
    for i in range(-k_, k_ + 1):
        for j in range(-k_, k_ + 1):
            r = rng.random(3)
            if r[0] < 0.3:
                dot(c + (i + r[1] - 0.5) * g, c + (j + r[2] - 0.5) * g)
    for line, o, kind in follow:
        D = np.array(wild_map._densify([tuple(v) for v in line], HEDGE_STEP_M), float)
        if len(D) < 3:
            continue
        T = np.gradient(D, axis=0)
        T /= np.maximum(1e-6, np.hypot(T[:, 0], T[:, 1]))[:, None]
        for sd_ in (-1.0, 1.0):
            P = D + np.stack([-T[:, 1], T[:, 0]], axis=1) * sd_ * o
            if kind == "trees":
                dots_along(P, (8.0, 26.0), 2.5, trees=0.4)
            else:
                dots_along(P, (10.0, 32.0), 1.5, fragments=True)
    return out


# (PLAN_CT2 T5b) A town's or a village's lordship on its own map: the same land as a castle's (_lordship), the open
# ground measured from its nearest plot, house or green (gardens and closes), then its fields (wider than a castle's
# demesne), then the woods out to the map's rim, where the far ring's treeline takes them on.
TOWN_OPEN_M = 25.0
TOWN_FIELDS_M = 110.0
TOWN_WOOD_MAX = 320
TOWN_TREES = 6000           # the woods' trees at most (the hedges besides): a POI wood's order, not a forest's
TOWN_CELL = 4.0


def town_stands(sid, setting, layout, biome="Plains", hf=None, hedges=None):
    """(T5b) WildStand records (the town's frame) outside its built area, seeded by its id: off every way (its width
    + 3 m), the river and streams (6 m past the bank), the sea or a lake (by the served ground `hf`), 20 m off the
    rim at most. `hedges`: a list the fields' hedge lines are added to (R4). Pure: reads no file, writes nothing."""
    S = float((layout or {}).get("size") or 0.0)
    if S < 100.0:
        return []
    n = int(math.ceil(S / TOWN_CELL)) + 1
    cc = (np.arange(n) + 0.5) * TOWN_CELL                 # cell centres, metres
    built = np.zeros((n, n), bool)                        # [z cell, x cell]
    nogo = np.zeros((n, n), bool)

    def mark(mask, pts, r):
        for px, pz in pts:
            i0, i1 = max(0, int((px - r) / TOWN_CELL)), min(n, int((px + r) / TOWN_CELL) + 1)
            j0, j1 = max(0, int((pz - r) / TOWN_CELL)), min(n, int((pz + r) / TOWN_CELL) + 1)
            if i0 < i1 and j0 < j1:
                X, Z = np.meshgrid(cc[i0:i1], cc[j0:j1])
                mask[j0:j1, i0:i1] |= np.hypot(X - px, Z - pz) <= r + TOWN_CELL * 0.5

    def along(line, step=2.0):
        for (ax, az), (bx, bz) in zip(line[:-1], line[1:]):
            k = max(1, int(math.hypot(bx - ax, bz - az) / step))
            for t in range(k + 1):
                yield ax + (bx - ax) * t / k, az + (bz - az) * t / k

    for p in list((layout.get("plots") or [])) + list(layout.get("greens") or []):
        P = np.asarray(p.get("poly") or [], float)
        if len(P) < 3:
            continue
        i0, i1 = max(0, int(P[:, 0].min() / TOWN_CELL)), min(n, int(P[:, 0].max() / TOWN_CELL) + 1)
        j0, j1 = max(0, int(P[:, 1].min() / TOWN_CELL)), min(n, int(P[:, 1].max() / TOWN_CELL) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        X, Z = np.meshgrid(cc[i0:i1], cc[j0:j1])
        inside = np.zeros(X.shape, bool)
        for (ax, az), (bx, bz) in zip(P, np.roll(P, -1, axis=0)):    # (even-odd)
            inside ^= ((az > Z) != (bz > Z)) & (X < ax + (Z - az) * (bx - ax) / ((bz - az) or 1e-9))
        built[j0:j1, i0:i1] |= inside
    for b in layout.get("buildings") or []:
        mark(built, [(float(b["x"]), float(b["z"]))], max(float(b.get("w") or 4), float(b.get("l") or 4)) / 2.0)
    cf = next((f for f in layout.get("features") or [] if isinstance(f, dict) and f.get("kind") == "castle"), None)         if layout.get("kind") == "estate" else None
    leat = []
    if cf is not None:
        # (PLAN_ESTATES E3) an estate has no town: the farm's centre is its castle - ward, lots, moat and the
        # palisade's ground are built, the leat, the ways and the palisade line kept clear
        from db import estate as _est, town_plan as _tp

        def fill(P, mask=built):
            P = np.asarray(P, float)
            if len(P) < 3:
                return
            i0, i1 = max(0, int(P[:, 0].min() / TOWN_CELL)), min(n, int(P[:, 0].max() / TOWN_CELL) + 1)
            j0, j1 = max(0, int(P[:, 1].min() / TOWN_CELL)), min(n, int(P[:, 1].max() / TOWN_CELL) + 1)
            X, Z = np.meshgrid(cc[i0:i1], cc[j0:j1])
            inside = np.zeros(X.shape, bool)
            for (ax, az), (bx, bz) in zip(P, np.roll(P, -1, axis=0)):
                inside ^= ((az > Z) != (bz > Z)) & (X < ax + (Z - az) * (bx - ax) / ((bz - az) or 1e-9))
            mask[j0:j1, i0:i1] |= inside
        for pg in list(cf.get("ward") or []) + list(cf.get("moat_band") or []):
            for rg in pg[:1]:
                fill(rg)
        for lot in cf.get("lots") or []:
            if not lot.get("dropped"):
                fill(lot.get("footprint") or ())
        for r in layout.get("reserved") or []:
            fill(r.get("poly") or ())
        # (review) the fields and pasture hold copses only, never a wood's stands; the orchard none of either
        farm, orch = np.zeros((n, n), bool), np.zeros((n, n), bool)
        for p in (layout.get("ground") or {}).get("patches") or []:
            if p["kind"] in ("fields", "pasture", "orchard"):
                fill(p["poly"], orch if p["kind"] == "orchard" else farm)
        ch = ((cf.get("moat") or {}).get("channel_to_river") or {}) if isinstance(cf.get("moat"), dict) else {}
        leat = [([tuple(q) for q in c["line"]], float(c.get("w") or 3.0) / 2.0 + 6.0)
                for c in (ch.get(k) for k in ("feed", "overflow")) if c and len(c.get("line") or ()) > 1]
        leat += [(_est.run_pts(r), 6.0) for r in cf.get("palisade") or []]
        leat += [([tuple(q) for q in w["pts"]], _tp.ROAD_HW.get(w.get("kind"), 2.6) + 6.0) for w in cf.get("ways") or []
                 if len(w.get("pts") or ()) > 1]
    if not built.any():
        built[n // 2, n // 2] = True
    kings = []
    for rd in layout.get("roads") or []:
        if rd.get("type") in ("bridge", "ford", "ferry"):
            continue
        a, b = (float(rd["x1"]), float(rd["z1"])), (float(rd["x2"]), float(rd["z2"]))
        if rd.get("type") == "kings_road":
            kings.append((*a, *b))
        mark(nogo, along([a, b]), float(rd.get("width") or 5.4) / 2.0 + 3.0)
    w = layout.get("water") or {}
    for ln in ([w["river"]] if isinstance(w.get("river"), dict) else []) + list(w.get("streams") or []):
        if len(ln.get("line") or []) > 1:
            mark(nogo, along(ln["line"]), float(ln.get("width") or 2.0) / 2.0 + 6.0)
    for ln, r_ in leat:
        if len(ln) > 1:
            mark(nogo, along(ln), r_)
    co = w.get("coast") if isinstance(w.get("coast"), dict) else None
    sea = float(co["level"]) if co and co.get("level") is not None else (0.25 if layout.get("has_coast") else None)
    if hf is not None and sea is not None:
        ix = np.clip(cc.astype(int), 0, hf.shape[1] - 1)
        jz = np.clip(cc.astype(int), 0, hf.shape[0] - 1)
        nogo |= hf[np.ix_(jz, ix)] < sea + 1.0
    d_built = ndimage.distance_transform_edt(~built) * TOWN_CELL
    d_nogo = ndimage.distance_transform_edt(~nogo) * TOWN_CELL if nogo.any() else np.full((n, n), 1e9)

    def at(arr, x, z):
        return float(arr[min(n - 1, max(0, int(z / TOWN_CELL))), min(n - 1, max(0, int(x / TOWN_CELL)))])

    def out_of(u, v, x, z):
        db = at(d_built, x, z)
        if cf is not None and (at(orch, x, z) or at(farm, x, z)):      # (an estate's farm: copses only; an orchard none)
            db = TOWN_OPEN_M if db >= TOWN_OPEN_M and not at(orch, x, z) else -1.0
        return None if db < TOWN_OPEN_M or min(x, z, S - x, S - z) < 6.0 or at(d_nogo, x, z) < 6.0 else (db, TOWN_OPEN_M)

    d_farm = ndimage.distance_transform_edt(~(farm | orch)) * TOWN_CELL if cf is not None and (farm | orch).any() else None

    def room(x, z):
        # (an estate's wood ends at its fields' edge: a stand off the farm never reaches over it)
        fm = at(d_farm, x, z) if d_farm is not None and at(d_farm, x, z) > 0.0 else 1e9
        return min(at(d_nogo, x, z) - TOWN_CELL * 0.5, min(x, z, S - x, S - z) + 20.0, at(d_built, x, z) - 10.0, fm)

    def band(u, v, x, z, r):
        db = at(d_built, x, z)
        return (TOWN_OPEN_M < db < TOWN_OPEN_M + TOWN_FIELDS_M + 40.0 and min(x, z, S - x, S - z) > r + 4.0
                and at(d_nogo, x, z) > r + TOWN_CELL * 0.5 and not (cf is not None and at(orch, x, z)))
    rv = w.get("river") if isinstance(w.get("river"), dict) else {}
    follow = [([k[:2], k[2:]], 10.0, "hedge") for k in kings]
    if cf is not None:      # (an estate's roads come routed, in short segments: welded into lines, lanes too, for verges)
        wl = []
        for rd in layout.get("roads") or []:
            if rd.get("type") in ("kings_road", "lane"):
                a, b = (float(rd["x1"]), float(rd["z1"])), (float(rd["x2"]), float(rd["z2"]))
                if wl and math.dist(wl[-1][-1], a) < 0.05:
                    wl[-1].append(b)
                else:
                    wl.append([a, b])
        follow = [(ln, 10.0, "hedge") for ln in wl]
    follow += [(rv["line"], float(rv.get("width") or 8.0) / 2.0 + 10.0, "trees")] if len(rv.get("line") or []) > 1 else []
    return _lordship(f"{sid}|town_woods", setting, S / 2.0, S / 2.0, biome, out_of, room, band, kings, TOWN_FIELDS_M,
                     TOWN_WOOD_MAX, TOWN_TREES, follow=follow, hedges=hedges, rim=lambda x, z: min(x, z, S - x, S - z),
                     ridge_max=None if cf is None else 2.0 * S)


def dress(conn, sid, x, y, setting, hf=None):
    """The settlement's dress. `x`, `y` its world position (map units), `setting` its blob's setting (or None),
    `hf` its served ground (the far plane is left out without one). Biome from the setting's own relief."""
    setting = setting if isinstance(setting, dict) else {}
    biome = "Hills" if setting.get("on_hills") else "Plains"
    mts = setting.get("mountains") if isinstance(setting.get("mountains"), dict) else None
    f = {"point": sid, "world": (float(x or 0.0), float(y or 0.0)),
         "mountains": ({"bearing": float(mts["bearing_deg"]),
                        "dist": float(mts.get("dist") or 0.0) * wild_map.M_PER_UNIT}
                       if mts and mts.get("bearing_deg") is not None else None)}
    out = {"biome": biome, "cover": dict(wild_map.COVER[biome]), "snow_line": None,
           "silhouettes": wild_map._silhouettes(conn, f)}
    if hf is not None and hf.ndim == 2 and min(hf.shape) >= 4:
        y0, gx, gz = far_plane(hf)
        out["far"] = {"y0": round(y0, 3), "grad": [round(gx, 5), round(gz, 5)]}
    return out
