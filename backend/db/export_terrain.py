import math
import numpy as np
from PIL import Image, ImageDraw
import json
import os
from scipy.interpolate import griddata


# --- The rule-2 river channel (PLAN_RIVERS_I R2b), cut into the heightfield ---------------
# Heights are normalised (x30 = heightmap units); lengths are map units.
_RIVER_V2_LAND_FLOOR = np.float32(0.0015)  # 0.045 in x30 height units (> 0, > valleys.ts LAND_MIN 0.03)
_RIVER_V2_HEIGHT_SCALE = 30.0
_CH_STEP = 0.30                      # bed profile sample spacing
_CH_DEPTH = (0.0045, 0.0085)         # bed under the land: base + per width (0.135..0.39 x30)
# Flat bed half-width floor: sqrt(2), so all four bilinear corners of any bed point lie on
# the flat bed, never on the rising bank (#23).
_CH_R_BED_MIN = 1.415
_CH_SLOPE = (0.013, 0.029)           # bank target slope: lowland (~0.39 x30/unit) + mountain extra
_CH_BANK = (2.8, 0.50, 18.0, 7.0)    # bank width: min + per width; max - mountain
# The steepest a bank may be (the C2 profile's peak, 1.875x its mean): where a cut is deep
# the bank widens into a valley side instead of a slot (#22). 1.25 x30/unit = 51 deg peak.
_CH_MAX_WALL = 1.25 / _RIVER_V2_HEIGHT_SCALE
# Grading ramps (most length upstream, fraction of the run so far, least slope).
_CH_RAMP_CONF = (20.0, 0.40, 0.0080)
_CH_RAMP_MOUTH = (22.0, 0.35, 0.0080)
_CH_RAMP_JOIN = (20.0, 0.40, 0.0065)
_CH_CORNER_MARGIN = 1.5              # a bank stops this short of another channel's bed (#21)
_CH_BANK_EASE = 0.25                 # most a bank's width changes per unit along its river
# A sea stroke's COAST is its final stretch below this smooth_mask: there (and only there)
# the bed may meet the sea; upstream of it the bed stays above the land floor (#11).
_CH_COAST_SM = 0.9
_CH_MAX_PASSES = 24


def _box_smooth_1d(arr, radius, passes=2):
    """Edge-clamped 1-D moving average. Preserves monotonicity."""
    n = len(arr)
    r = int(round(radius))
    if r <= 0 or n < 2:
        return arr.astype(np.float64, copy=True)
    cur = arr.astype(np.float64, copy=True)
    w = 2 * r + 1
    for _ in range(passes):
        padded = np.pad(cur, (r, r), mode="edge")
        cs = np.empty(len(padded) + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(padded, out=cs[1:])
        cur = (cs[w:] - cs[:-w]) / float(w)
    return cur


def _float32_norm_floor_for_h30(target_h30):
    """Largest float32 normalized height `h` such that float32(h * 30.0) <= target_h30."""
    scale32 = np.float32(_RIVER_V2_HEIGHT_SCALE)
    cand = np.float32(target_h30 / _RIVER_V2_HEIGHT_SCALE)
    while float(np.float32(cand * scale32)) > target_h30:
        nxt = np.nextafter(cand, np.float32(-np.inf))
        if nxt == cand:
            break
        cand = nxt
    return cand


def _corners(x, y):
    """The four bilinear corners (row, col, weight) of the point (x, y)."""
    x0 = int(math.floor(x))
    y0 = int(math.floor(y))
    fx = x - x0
    fy = y - y0
    return (
        (y0, x0, (1.0 - fx) * (1.0 - fy)),
        (y0, x0 + 1, fx * (1.0 - fy)),
        (y0 + 1, x0, (1.0 - fx) * fy),
        (y0 + 1, x0 + 1, fx * fy),
    )


def _corner_val(h30, corners):
    (r0, c0, w0), (r1, c1, w1), (r2, c2, w2), (r3, c3, w3) = corners
    return float(h30[r0, c0]) * w0 + float(h30[r1, c1]) * w1 + float(h30[r2, c2]) * w2 + float(h30[r3, c3]) * w3


def _clamp_step_monotone(H, h30, min_corners, cur_corners, run_min, is_inland, scale32):
    """Lower only increasing-weight corners at `cur_corners` to restore vk <= run_min.

    Solving over P = {c : w_cur[c] > w_min[c]} never lowers upstream anchor corners
    (dw <= 0), preventing a single nearby sub-zero lake/coast corner from collapsing
    adjacent land corners below sea level. When `is_inland` is True, targets are
    unconditionally floored at `_RIVER_V2_LAND_FLOOR` so inland rivers never carve
    sea-level canals.
    """
    w_min_map = {}
    for rr, cc, wt in min_corners:
        if wt > 0.0:
            w_min_map[(rr, cc)] = wt
    w_cur_map = {}
    for rr, cc, wt in cur_corners:
        if wt > 0.0:
            w_cur_map[(rr, cc)] = wt

    all_keys = list(w_cur_map.keys())
    for rc in w_min_map:
        if rc not in w_cur_map:
            all_keys.append(rc)

    shares_corner = any(rc in w_min_map for rc in w_cur_map)
    inc_keys = [
        rc for rc in w_cur_map if w_cur_map[rc] > w_min_map.get(rc, 0.0) + 1e-12
    ]
    if not inc_keys:
        return False

    if not shares_corner:
        # Disjoint cells: clamping any corner > run_min down to run_min solves vk <= run_min in 1 step.
        s_clamp = [rc for rc in inc_keys if float(h30[rc[0], rc[1]]) > run_min]
        tgt_h30 = run_min
    else:
        # Overlapping cells: exact 1-step solve over increasing-weight corners only.
        s_clamp = list(inc_keys)
        tgt_h30 = run_min
        for _ in range(len(inc_keys) + 1):
            if not s_clamp:
                break
            s_set = set(s_clamp)
            denom = sum(w_cur_map[rc] - w_min_map.get(rc, 0.0) for rc in s_clamp)
            if denom <= 1e-15:
                s_clamp = []
                break
            num = sum(
                (w_min_map.get(rc, 0.0) - w_cur_map.get(rc, 0.0)) * float(h30[rc[0], rc[1]])
                for rc in all_keys
                if rc not in s_set
            )
            m_val = num / denom
            next_s = [rc for rc in s_clamp if float(h30[rc[0], rc[1]]) > m_val + 1e-15]
            if len(next_s) == len(s_clamp):
                tgt_h30 = m_val
                break
            s_clamp = next_s

    if not s_clamp:
        return False

    tgt_h = _float32_norm_floor_for_h30(tgt_h30)
    if is_inland and tgt_h < _RIVER_V2_LAND_FLOOR:
        tgt_h = _RIVER_V2_LAND_FLOOR
    tgt_h30_f32 = np.float32(tgt_h * scale32)
    changed = False
    for rr, cc in s_clamp:
        if H[rr, cc] > tgt_h:
            H[rr, cc] = tgt_h
            h30[rr, cc] = tgt_h30_f32
            changed = True
    return changed


def _densify_stroke(points, widths, step=_CH_STEP):
    """Samples every <= `step` along the polyline, every vertex kept, widths interpolated:
    (xs, ys, ws, arc s, the de-duplicated vertices)."""
    pts = [(float(points[0][0]), float(points[0][1]))]
    wid = [float(widths[0])]
    for p, w in zip(points[1:], widths[1:]):
        if math.hypot(float(p[0]) - pts[-1][0], float(p[1]) - pts[-1][1]) > 1e-9:
            pts.append((float(p[0]), float(p[1])))
            wid.append(float(w))
    if len(pts) < 2:
        return None
    P = np.asarray(pts, dtype=np.float64)
    W = np.clip(np.asarray(wid, dtype=np.float64), 0.8, 12.0)
    n_sub = np.maximum(1, np.ceil(np.hypot(*np.diff(P, axis=0).T) / step).astype(np.int64))
    seg = np.repeat(np.arange(len(n_sub)), n_sub)
    t = np.concatenate([np.arange(1, m + 1, dtype=np.float64) / m for m in n_sub])
    xs = np.r_[P[0, 0], P[seg, 0] + (P[seg + 1, 0] - P[seg, 0]) * t]
    ys = np.r_[P[0, 1], P[seg, 1] + (P[seg + 1, 1] - P[seg, 1]) * t]
    ws = np.r_[W[0], W[seg] + (W[seg + 1] - W[seg]) * t]
    s = np.r_[0.0, np.cumsum(np.hypot(np.diff(xs), np.diff(ys)))]
    return xs, ys, ws, s, pts


def _cell_crossing_points(orig_pts, w_cols, h_rows, max_step=0.35):
    """Build ordered points along `orig_pts` including every integer grid-line crossing.

    Every consecutive pair lies inside a single unit grid square, so bilinear
    interpolation along the sub-segment is a single quadratic polynomial.
    """
    max_x = w_cols - 1.001
    max_y = h_rows - 1.001
    cx = []
    cy = []

    for i in range(len(orig_pts) - 1):
        ax = min(max_x, max(0.0, float(orig_pts[i][0])))
        ay = min(max_y, max(0.0, float(orig_pts[i][1])))
        bx = min(max_x, max(0.0, float(orig_pts[i + 1][0])))
        by = min(max_y, max(0.0, float(orig_pts[i + 1][1])))
        dx = bx - ax
        dy = by - ay
        seg_len = math.hypot(dx, dy)
        if seg_len <= 1e-12:
            if not cx:
                cx.append(ax)
                cy.append(ay)
            continue

        ts = [0.0, 1.0]
        if abs(dx) > 1e-12:
            lo = int(math.floor(min(ax, bx))) + 1
            hi = int(math.ceil(max(ax, bx))) - 1
            for gx in range(lo, hi + 1):
                t = (gx - ax) / dx
                if 0.0 < t < 1.0:
                    ts.append(t)
        if abs(dy) > 1e-12:
            lo = int(math.floor(min(ay, by))) + 1
            hi = int(math.ceil(max(ay, by))) - 1
            for gy in range(lo, hi + 1):
                t = (gy - ay) / dy
                if 0.0 < t < 1.0:
                    ts.append(t)

        ts.sort()
        dedup = [ts[0]]
        for t in ts[1:]:
            if t - dedup[-1] > 1e-9:
                dedup.append(t)
        if dedup[-1] < 1.0:
            dedup[-1] = 1.0

        # Subdivide any long single-cell span (e.g. axis-aligned or near-diagonal)
        final_ts = [dedup[0]]
        for j in range(len(dedup) - 1):
            t0 = dedup[j]
            t1 = dedup[j + 1]
            span_len = (t1 - t0) * seg_len
            if span_len > max_step:
                n_div = int(math.ceil(span_len / max_step))
                for m in range(1, n_div):
                    final_ts.append(t0 + (t1 - t0) * (m / float(n_div)))
            final_ts.append(t1)

        start_k = 0 if not cx else 1
        for t in final_ts[start_k:]:
            cx.append(ax + dx * t)
            cy.append(ay + dy * t)

    if len(cx) < 2:
        return None, None
    return np.asarray(cx, dtype=np.float64), np.asarray(cy, dtype=np.float64)


def _grade_into(prof, s, j, target, l_max, frac, slope_min):
    """Lower prof[:j+1] onto a straight ramp falling to `target` at sample j, over at most
    `l_max` (and `frac` of the run so far) upstream, steep enough to meet the profile there."""
    s_j = float(s[j])
    length = min(l_max, frac * s_j)
    slope = slope_min
    if length > 1e-6:
        e = int(np.searchsorted(s[: j + 1], s_j - length))
        slope = max(slope_min, (float(np.min(prof[: e + 1])) - target) / length)
    prof[: j + 1] = np.minimum(prof[: j + 1], target + slope * (s_j - s[: j + 1]))


def _cap_foreign_banks(prep):
    """#21: a bank never cuts below another channel's bed - another river's, or the same
    river's own reach across a bend or meander neck - except within a confluence's grading
    ramps, where the two beds already meet at one height. Where it would, the bank narrows
    (easing along the river) just enough to have climbed to that bed _CH_CORNER_MARGIN short
    of it - the land between a slope or spur - instead of cutting a slot along the higher bed."""
    from scipy.spatial import cKDTree
    k = 4   # every 4th sample (1.2 units) is enough
    sel = [np.unique(np.r_[np.arange(0, len(p["xs"]), k), len(p["xs"]) - 1]) for p in prep]

    def cat(f):
        return np.concatenate([f(p)[i] for p, i in zip(prep, sel)])
    X, Y, S, G, BED = (cat(lambda p, q=q: p[q]) for q in ("xs", "ys", "s", "g", "bed"))
    RB, BW = cat(lambda p: p["r_bed"]), cat(lambda p: p["bank_w"])
    SID = np.concatenate([np.full(len(i), t) for t, i in enumerate(sel)])
    conf = np.array([p["conf_xy"] if p["conf_xy"] is not None else (np.nan, np.nan) for p in prep])
    pairs = cKDTree(np.c_[X, Y]).query_pairs(float((RB + BW).max() + RB.max() + _CH_CORNER_MARGIN),
                                             output_type="ndarray")
    if len(pairs) == 0:
        return
    a, b = pairs[:, 0], pairs[:, 1]
    d = np.hypot(X[a] - X[b], Y[a] - Y[b])
    # The same river only across a bend: an arc gap over the straight gap.
    other = np.where(SID[a] == SID[b], np.abs(S[a] - S[b]) > d + 1.0, True)
    with np.errstate(invalid="ignore"):
        for c in (conf[SID[a]], conf[SID[b]]):
            near_a = np.hypot(X[a] - c[:, 0], Y[a] - c[:, 1]) < _CH_RAMP_JOIN[0] + 2.0
            near_b = np.hypot(X[b] - c[:, 0], Y[b] - c[:, 1]) < _CH_RAMP_JOIN[0] + 2.0
            other &= ~(near_a & near_b)
    u_tab = np.linspace(0.0, 1.0, 257)
    s_tab = u_tab * u_tab * u_tab * (10.0 + u_tab * (-15.0 + 6.0 * u_tab))
    cap = np.full(len(X), np.inf)
    for i, j in ((a, b), (b, a)):
        # j's bank surface at the near edge of i's bed, over land of i's height: where it is
        # below i's bed, j's bank is narrowed just enough to have climbed to i's bed there.
        dd = np.maximum(d - RB[i] - _CH_CORNER_MARGIN, 0.0)
        u = np.clip((dd - RB[j]) / np.maximum(BW[j], 1e-6), 0.0, 1.0)
        rise = np.maximum(G[i] - BED[j], 1e-9)
        surf = BED[j] + rise * u * u * u * (10.0 + u * (-15.0 + 6.0 * u))
        hit = other & (dd < RB[j] + BW[j]) & (surf < BED[i] - 1e-5)
        u_need = np.interp(np.clip((BED[i] - BED[j]) / rise, 0.0, 1.0)[hit], s_tab, u_tab)
        np.minimum.at(cap, j[hit], RB[j[hit]] + np.maximum(dd[hit] - RB[j[hit]], 0.0) / np.maximum(u_need, 1e-3))
    off = 0
    for p, i in zip(prep, sel):
        c_s = cap[off:off + len(i)]
        off += len(i)
        if not np.isfinite(c_s).any():
            continue
        f = np.full(len(p["s"]), np.inf)
        f[i] = np.maximum(c_s - p["r_bed"][i], 0.5)
        p["bank_w"] = np.minimum(p["bank_w"], _lipschitz_below(f, p["s"]))


def _lipschitz_below(f, s, slope=_CH_BANK_EASE):
    """min_k f[k] + slope * |s - s[k]|: the largest profile under `f` that changes by at most
    `slope` per unit of river - so neighbouring cross-sections never differ by a step."""
    ss = slope * s
    return np.minimum(ss + np.minimum.accumulate(f - ss), np.minimum.accumulate((f + ss)[::-1])[::-1] - ss)


def _stamp_channel(H, h0, smooth_mask, p, floor):
    """Lower the land round one stroke to its channel: the flat bed out to r_bed, a C2 bank
    rising to the untouched land at r_bed + bank_w. Each texel is evaluated once per ~6-unit
    chunk of the stroke against its nearest bed sample (#25), and only ever lowered. A texel
    beyond a chunk's end belongs to the next chunk: no chunk's end is a round cap reaching up
    or down its own river (only the stroke's own two ends are)."""
    from scipy.spatial import cKDTree
    rows, cols = H.shape
    xs, ys, s, bed = p["xs"], p["ys"], p["s"], p["bed"]
    rb = p["r_bed"]
    bw = p["bank_w"]
    ro = rb + bw
    n = len(xs)
    tx, ty = np.gradient(xs), np.gradient(ys)
    tl = np.maximum(np.hypot(tx, ty), 1e-9)
    tx, ty = tx / tl, ty / tl
    chunk = 20
    for a in range(0, n - 1, chunk):
        b = min(n, a + chunk + 1)
        rmax = float(ro[a:b].max())
        step = max(1, int(0.5 * rmax / _CH_STEP))
        rw = int(math.ceil(rmax + 0.5 * step * _CH_STEP)) + 1
        seeds = np.unique(np.r_[np.arange(a, b, step), b - 1])
        off = np.arange(-rw, rw + 1)
        rr = (np.floor(ys[seeds]).astype(np.int64)[:, None, None] + off[None, :, None])
        cc = (np.floor(xs[seeds]).astype(np.int64)[:, None, None] + off[None, None, :])
        rr, cc = np.broadcast_arrays(rr, cc)
        ok = (rr >= 0) & (rr < rows) & (cc >= 0) & (cc < cols)
        flat = np.unique(rr[ok] * cols + cc[ok])
        rr, cc = np.divmod(flat, cols)
        land = h0[rr, cc] > 0.0
        rr, cc = rr[land], cc[land]
        if len(rr) == 0:
            continue
        d, j = cKDTree(np.c_[xs[a:b], ys[a:b]]).query(np.c_[cc, rr].astype(np.float64))
        j = j + a
        t = (cc - xs[j]) * tx[j] + (rr - ys[j]) * ty[j]
        m = (d < ro[j]) & ~((j == a) & (a > 0) & (t < -0.05)) & ~((j == b - 1) & (b < n) & (t > 0.05))
        rr, cc, d, j = rr[m], cc[m], d[m], j[m]
        u = np.clip((d - rb[j]) / np.maximum(bw[j], 1e-6), 0.0, 1.0)
        s_bank = u * u * u * (10.0 + u * (-15.0 + 6.0 * u))   # C2: no hard edge or halo
        hv = h0[rr, cc].astype(np.float64)
        surf = np.maximum(bed[j] + (hv - bed[j]) * s_bank, floor)
        coast = s[j] > p["s_coast"]
        if coast.any():
            # The mouth meets the coast pin at the shoreline, only within r_bed + 1.5.
            sm = smooth_mask[rr, cc].astype(np.float64)
            t_coast = coast * (1.0 - _smoothstep01(0.55, 0.75, sm)) * (1.0 - _smoothstep01(rb[j], rb[j] + 1.5, d))
            surf = surf * (1.0 - t_coast) + np.minimum(surf, surf * sm - 0.15 * (1.0 - sm)) * t_coast
        H[rr, cc] = np.minimum(H[rr, cc], surf.astype(np.float32))


def _smoothstep01(a, b, x):
    from db.settlement_setting import _smooth01
    return _smooth01(a, b, x)


def _bilinear_sample(arr, xs, ys):
    from db.settlement_setting import bilinear_heights
    return bilinear_heights(arr, xs, ys)


def _carve_river_channels_v2(height_array, land_array, smooth_mask, strokes):
    """Rule-2 narrow natural monotonic channel carving directly into `height_array`.

    - Operates AFTER fractal noise, inland land clamp, and coast pin so one
      heightfield feeds heightmap.bin, colormap.png, Terrain, and wild/town scenes.
    - Purely deterministic: draws nothing from global `random` or `np.random`.
    - `strokes` are mg.river_strokes_v2 (parents before children, with widths).
    - Two-pass monotonic bed profile (bottom-up then top-down) across the confluence
      DAG so tributaries meet their parent's bed cleanly with zero uphill step.
    - C2 cross-section: shallow bed and gentle banks on flat plains, valley sides no
      steeper than _CH_MAX_WALL where a river cuts a rise, a mouth notch at the coast,
      inland land kept strictly > 0.0, banks kept off other channels' beds.
    - Final continuous float32 bilinear monotonicity pass guarantees 0 uphill along
      every stroke and across every confluence on the exported height_data array.
    """
    h_rows, w_cols = height_array.shape
    floor = float(_RIVER_V2_LAND_FLOOR)
    by_id = {st.get("stem_id"): st for st in strokes}

    def _depth(st):
        d, pid = 0, st.get("parent_stem_id")
        while pid is not None and pid in by_id and d <= len(strokes):
            d, pid = d + 1, by_id[pid].get("parent_stem_id")
        return d

    prep = []
    idx_of = {}
    for st in sorted(strokes, key=_depth):   # parents before children (stable)
        pts, wid = st.get("points"), st.get("widths")
        if not pts or len(pts) < 2 or wid is None or len(wid) != len(pts):
            continue
        dens = _densify_stroke(pts, wid)
        if dens is None:
            continue
        xs, ys, ws, s, orig = dens
        cx, cy = _cell_crossing_points(orig, w_cols, h_rows, max_step=0.35)
        if cx is None:
            continue
        conf = st.get("confluence_xy")
        p = {"xs": xs, "ys": ys, "ws": ws, "s": s, "cx": cx, "cy": cy, "children": [],
             "parent_idx": idx_of.get(st.get("parent_stem_id")), "join_idx": -1,
             "conf_xy": (float(conf[0]), float(conf[1])) if conf is not None else None}
        p["reaches_sea"] = p["parent_idx"] is None and bool(st.get("is_main_stem", True))
        if p["parent_idx"] is not None:
            q = p["conf_xy"] or (xs[-1], ys[-1])
            par = prep[p["parent_idx"]]
            p["join_idx"] = int(np.argmin((par["xs"] - q[0]) ** 2 + (par["ys"] - q[1]) ** 2))
            par["children"].append((len(prep), p["join_idx"]))
        idx_of[st.get("stem_id")] = len(prep)
        prep.append(p)
    if not prep:
        return height_array

    h0 = height_array.astype(np.float32, copy=True)
    H = h0.copy()

    # The raw bed: a little under the land, under all four (land) corners, above the floor;
    # and where a sea stroke's coast begins.
    for p in prep:
        xs, ys, ws = p["xs"], p["ys"], p["ws"]
        g = _bilinear_sample(h0, xs, ys)
        x0 = np.floor(np.clip(xs, 0.0, w_cols - 1.001)).astype(np.int64)
        y0 = np.floor(np.clip(ys, 0.0, h_rows - 1.001)).astype(np.int64)
        c4 = np.stack([h0[y0, x0], h0[y0, x0 + 1], h0[y0 + 1, x0], h0[y0 + 1, x0 + 1]]).astype(np.float64)
        g_min4 = np.where(c4 > 0.0, c4, np.inf).min(axis=0)
        g_min4 = np.where(np.isfinite(g_min4), g_min4, floor)
        depth = _CH_DEPTH[0] + _CH_DEPTH[1] * np.clip((ws - 1.0) / 4.5, 0.0, 1.0)
        p["raw"] = np.maximum(np.minimum(g_min4, np.maximum(g, floor) - depth), floor)
        p["g"] = g
        p["s_coast"] = math.inf
        if p["reaches_sea"]:
            pos = np.nonzero(g > 0.0)[0]
            p["last_land"] = int(pos[-1]) if len(pos) else 0
            inl = np.nonzero(_bilinear_sample(smooth_mask, xs, ys) >= _CH_COAST_SM)[0]
            p["s_coast"] = float(p["s"][inl[-1]]) if len(inl) else -1.0

    # Pass 1 (bottom-up): a parent's bed at a confluence is <= its tributary's.
    end_bed = [0.0] * len(prep)
    for i in range(len(prep) - 1, -1, -1):
        p = prep[i]
        s = p["s"]
        raw = p["raw"].copy()
        for c_idx, j_idx in p["children"]:
            if end_bed[c_idx] < raw[j_idx]:
                _grade_into(raw, s, j_idx, end_bed[c_idx], *_CH_RAMP_CONF)
        bed = np.minimum.accumulate(raw)
        # Round sharp drop lips, never lifting the bed or digging a pit at the spring.
        t_spring = _smoothstep01(0.0, 4.5, s)
        bed = np.minimum.accumulate(bed * (1.0 - t_spring) + np.minimum(bed, _box_smooth_1d(bed, 8)) * t_spring)
        if p["reaches_sea"]:
            _grade_into(bed, s, p["last_land"], floor, *_CH_RAMP_MOUTH)
            bed = np.minimum.accumulate(bed)
        p["bed"] = np.maximum(bed, floor)
        end_bed[i] = float(p["bed"][-1])

    # Pass 2 (top-down): each tributary graded down to its parent's bed at the confluence.
    for p in prep:
        if p["parent_idx"] is None:
            continue
        target = float(prep[p["parent_idx"]]["bed"][p["join_idx"]])
        bed = p["bed"].copy()
        _grade_into(bed, p["s"], len(bed) - 1, target, *_CH_RAMP_JOIN)
        p["bed"] = np.maximum(np.minimum.accumulate(bed), target)

    # The cross-section: flat bed, then a bank as wide as the cut needs at the target slope -
    # wider still (a valley side) wherever the land it climbs back to (the rim, read on both
    # banks out to its edge) would make it steeper than _CH_MAX_WALL (#22).
    for p in prep:
        ws, g, xs, ys = p["ws"], p["g"], p["xs"], p["ys"]
        p["r_bed"] = np.maximum(0.5 * ws, _CH_R_BED_MIN)
        need = 1.875 * np.maximum(0.0, g - p["bed"])
        mtn = _smoothstep01(0.30, 0.65, g)
        bank_w = np.clip(need / (_CH_SLOPE[0] + _CH_SLOPE[1] * mtn), _CH_BANK[0] + _CH_BANK[1] * ws,
                         _CH_BANK[2] - _CH_BANK[3] * mtn)
        tx, ty = np.gradient(xs), np.gradient(ys)
        tl = np.maximum(np.hypot(tx, ty), 1e-9)
        for _ in range(2):
            ro = p["r_bed"] + bank_w
            rim = g
            for f in (0.35, 0.7, 1.0):
                for sg in (-1.0, 1.0):
                    rim = np.maximum(rim, _bilinear_sample(h0, xs - sg * f * ro * ty / tl, ys + sg * f * ro * tx / tl))
            bank_w = np.maximum(bank_w, 1.875 * (rim - p["bed"]) / _CH_MAX_WALL)
        bank_w = np.maximum(bank_w, _box_smooth_1d(bank_w, radius=14))
        p["bank_w"] = -_lipschitz_below(-bank_w, p["s"], slope=1.0)   # a wide reach narrows gradually
    _cap_foreign_banks(prep)
    for p in prep:
        _stamp_channel(H, h0, smooth_mask, p, floor)

    # Inland (upstream of the coast), a land-polygon corner the coast pin eroded below the
    # floor where a river grazes a lake or bay is lifted to the floor, so the graze cannot pull
    # the inland bed under the sea. Never in a mouth's coastal stretch (#11).
    floor32 = _RIVER_V2_LAND_FLOOR
    for p in prep:
        cx, cy = p["cx"], p["cy"]
        p["s_chk"] = np.r_[0.0, np.cumsum(np.hypot(np.diff(cx), np.diff(cy)))]
        k = p["s_chk"] <= p["s_coast"]
        x0 = np.floor(cx[k]).astype(np.int64)
        y0 = np.floor(cy[k]).astype(np.int64)
        fx, fy = cx[k] - x0, cy[k] - y0
        rr = np.concatenate([y0, y0, y0 + 1, y0 + 1])
        cc = np.concatenate([x0, x0 + 1, x0, x0 + 1])
        wt = np.concatenate([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy])
        lift = (wt > 0.0) & (land_array[rr, cc] > 0.5) & (H[rr, cc] < floor32)
        H[rr[lift], cc[lift]] = floor32

    # --- Exact continuous float32 bilinear monotonicity pass ---
    # Every consecutive pair in (cx, cy) lies inside a single unit grid square, so the
    # bilinear interpolant on each sub-segment is a single quadratic f(t):
    # f'(t) <= 0 on [0, 1] iff f'(0) <= 0 and f'(1) <= 0. _clamp_step_monotone keeps h30
    # in step with H, so h30 is built once (#26).
    scale32 = np.float32(_RIVER_V2_HEIGHT_SCALE)
    h30 = (H * scale32).astype(np.float32)
    for _pass in range(_CH_MAX_PASSES):
        any_changed = False
        for p in prep:
            cx, cy, s_chk = p["cx"], p["cy"], p["s_chk"]
            dx = cx[1:] - cx[:-1]
            dy = cy[1:] - cy[:-1]
            x0_seg = np.clip(np.floor(0.5 * (cx[:-1] + cx[1:])).astype(np.int64), 0, w_cols - 2)
            y0_seg = np.clip(np.floor(0.5 * (cy[:-1] + cy[1:])).astype(np.int64), 0, h_rows - 2)
            fx0 = cx[:-1] - x0_seg
            fy0 = cy[:-1] - y0_seg
            h00 = h30[y0_seg, x0_seg].astype(np.float64)
            h10 = h30[y0_seg, x0_seg + 1].astype(np.float64)
            h01 = h30[y0_seg + 1, x0_seg].astype(np.float64)
            h11 = h30[y0_seg + 1, x0_seg + 1].astype(np.float64)
            axy = h00 - h10 - h01 + h11
            fp0 = (h10 - h00) * dx + (h01 - h00) * dy + axy * (fx0 * dy + fy0 * dx)
            twoA = 2.0 * axy * dx * dy
            fp1 = fp0 + twoA

            vals_v = _bilinear_sample(h30, cx, cy)
            viol = (vals_v[1:] > vals_v[:-1]) | (fp0 > 1e-12) | (fp1 > 1e-12)
            # Forward corner-clamp sweep (increasing-weight exact 1-step solve) over every
            # crossing point plus interior quadratic extrema t*, from the first violation on:
            # before it the bed already falls, so the running minimum is that point's height.
            k0 = int(np.argmax(viol)) if viol.any() else len(dx)
            min_corners = _corners(float(cx[k0]), float(cy[k0]))
            run_min = _corner_val(h30, min_corners)
            for k in range(k0, len(dx)):
                chk = []
                if (fp0[k] > 1e-12) != (fp1[k] > 1e-12) and abs(twoA[k]) > 1e-15:
                    t_star = -fp0[k] / twoA[k]
                    if 1e-9 < t_star < 1.0 - 1e-9:
                        chk.append((float(cx[k] + t_star * dx[k]), float(cy[k] + t_star * dy[k]),
                                    float(s_chk[k] + t_star * (s_chk[k + 1] - s_chk[k]))))
                chk.append((float(cx[k + 1]), float(cy[k + 1]), float(s_chk[k + 1])))
                for px, py, ps in chk:
                    cur_corners = _corners(px, py)
                    vk = _corner_val(h30, cur_corners)
                    if vk > run_min:
                        if _clamp_step_monotone(H, h30, min_corners, cur_corners, run_min,
                                                ps <= p["s_coast"], scale32):
                            any_changed = True
                        run_min = min(run_min, _corner_val(h30, min_corners))
                        vk = _corner_val(h30, cur_corners)
                    if vk <= run_min:
                        run_min = vk
                        min_corners = cur_corners

            # Always verify the confluence step if confluence_xy differs from the last point,
            # even when the tributary itself is already monotone along (cx, cy).
            if p["parent_idx"] is not None and p["conf_xy"] is not None:
                qx = min(w_cols - 1.001, max(0.0, p["conf_xy"][0]))
                qy = min(h_rows - 1.001, max(0.0, p["conf_xy"][1]))
                if math.hypot(qx - float(cx[-1]), qy - float(cy[-1])) > 1e-6:
                    conf_corners = _corners(qx, qy)
                    if _corner_val(h30, conf_corners) > run_min:
                        if _clamp_step_monotone(H, h30, min_corners, conf_corners, run_min, True, scale32):
                            any_changed = True
        if not any_changed:
            break
    else:
        print(f"[rivers] channel monotonicity still changing after {_CH_MAX_PASSES} passes")
    return H


def export_terrain_data(mg, map_nodes, out_dir=None, river_course_rule=None):
    print("Exporting terrain heightmap and colormap...")
    # (PLAN_RIVERS_I) the river course rule: None = the forge's own (mg.river_course_rule), else
    # the constant. Rule 1 is byte-identical to every world before Rivers I (rivers_golden.py).
    # Rule 2 (R0): no trench, Mountain height continuous with County at the mountain threshold,
    # inland land kept above the water. Every np.random draw below is made in the same order
    # under both rules.
    if river_course_rule is None:
        from db.settlement_setting import RIVER_COURSE_RULE
        river_course_rule = getattr(mg, "river_course_rule", RIVER_COURSE_RULE)
    trench = int(river_course_rule) < 2
    m_thr = getattr(mg, "mountain_threshold", None)

    width = mg.width
    height = mg.height
    
    # Rasterize Heightmap polygons
    print("Rasterizing Heightmap...")
    # Rasterize Heightmap polygons
    print("Rasterizing Heightmap...")
    from PIL import ImageFilter
    
    # We will draw base heights, and a separate land mask to keep coasts sharp!
    height_img = Image.new("F", (width, height), 0.0)
    h_draw = ImageDraw.Draw(height_img)
    
    land_img = Image.new("F", (width, height), 0.0)
    l_draw = ImageDraw.Draw(land_img)
    
    strict_mountain_img = Image.new("F", (width, height), 0.0)
    sm_draw = ImageDraw.Draw(strict_mountain_img)
    
    sea_depth_img = Image.new("F", (width, height), 0.0)
    sd_draw = ImageDraw.Draw(sea_depth_img)
    
    # Draw order: Sea -> County -> Mountain to ensure stacking is correct
    for n in map_nodes:
        if n.get("type") == "Sea":
            # Sea elevation is negative. We'll map it to positive depth: depth = -elevation
            # E.g. elevation -0.5 -> depth 0.5. 
            elev = n.get("elevation", 0.0)
            depth_val = min(1.0, max(0.0, -elev))
            
            poly_str = n.get("polygon")
            if poly_str:
                coords_list = json.loads(poly_str)
                for coords in coords_list:
                    pts = [(pt[0], pt[1]) for pt in coords]
                    h_draw.polygon(pts, fill=0.0)
                    sd_draw.polygon(pts, fill=depth_val)
                    
    for n in map_nodes:
        if n.get("type") == "County":
            val = n.get("elevation", 0.5) * 0.4 + 0.05
            poly_str = n.get("polygon")
            if poly_str:
                coords_list = json.loads(poly_str)
                for coords in coords_list:
                    pts = [(pt[0], pt[1]) for pt in coords]
                    h_draw.polygon(pts, fill=val)
                    l_draw.polygon(pts, fill=1.0)
                    
    for n in map_nodes:
        if n.get("type") == "Mountain":
            if trench or m_thr is None:
                val = (n.get("elevation", 0.8) - 0.7) * 0.8 + 0.2
            else:
                # Rule 2: rise from the County height at the threshold, so a range's foot
                # meets the shire's top instead of stepping down (at T 0.85 the old fill
                # sat 0.07 BELOW the highest county).
                val = m_thr * 0.4 + 0.05 + (n.get("elevation", 0.8) - m_thr) * 0.8
            poly_str = n.get("polygon")
            if poly_str:
                coords_list = json.loads(poly_str)
                for coords in coords_list:
                    pts = [(pt[0], pt[1]) for pt in coords]
                    h_draw.polygon(pts, fill=val)
                    l_draw.polygon(pts, fill=1.0)
                    sm_draw.polygon(pts, fill=1.0)
                    
    print("Rasterizing Rivers for carving...")
    river_img = Image.new("F", (width, height), 0.0)
    r_draw = ImageDraw.Draw(river_img)
    
    for e in (mg.edges if trench else ()):   # rule 2: no trench, nothing to rasterise
        if e.get("type") == "HAS_RIVER":
            path_str = e.get("path")
            if path_str:
                path = json.loads(path_str)
                pts = [(pt[0], pt[1]) for pt in path]
                if len(pts) > 1:
                    # Draw a slightly thick line for the river channel
                    r_draw.line(pts, fill=1.0, width=5)
                    
    print("Smoothing heightmap and generating noise...")
    from scipy.ndimage import gaussian_filter, zoom
    height_array = np.array(height_img, dtype=np.float32)
    land_array = np.array(land_img, dtype=np.float32)
    strict_mountain_array = np.array(strict_mountain_img, dtype=np.float32)
    
    # Smooth hills heavily, but keep land mask sharp (sigma 1.5)
    height_array = gaussian_filter(height_array, sigma=10)
    smooth_mask = gaussian_filter(land_array, sigma=1.5)
    
    # The strict mountain mask ensures extreme noise only affects actual mountain tiles
    strict_mountain_mask = gaussian_filter(strict_mountain_array, sigma=5.0)
    
    # Generate Fractal Noise for mountains so they aren't flat
    # We will blend two types of mountains: Rolling (low freq) and Peaky (high freq)
    noise_roll_base = np.random.uniform(-1.0, 1.0, (height//16, width//16)).astype(np.float32)
    noise_roll = zoom(noise_roll_base, (height / (height//16), width / (width//16)), order=3)
    
    noise_peak_base1 = np.random.uniform(-1.0, 1.0, (height//8, width//8)).astype(np.float32)
    noise_peak1 = zoom(noise_peak_base1, (height / (height//8), width / (width//8)), order=3)
    
    noise_peak_base2 = np.random.uniform(-1.0, 1.0, (height//4, width//4)).astype(np.float32)
    noise_peak2 = zoom(noise_peak_base2, (height / (height//4), width / (width//4)), order=3)
    
    # Generate EXTREME noise (1.5x spread)
    ext_roll_base = np.random.uniform(-1.0, 1.0, (int(height//24), int(width//24))).astype(np.float32)
    ext_roll = zoom(ext_roll_base, (height / int(height//24), width / int(width//24)), order=3)
    
    ext_peak_base1 = np.random.uniform(-1.0, 1.0, (int(height//12), int(width//12))).astype(np.float32)
    ext_peak1 = zoom(ext_peak_base1, (height / int(height//12), width / int(width//12)), order=3)
    
    ext_peak_base2 = np.random.uniform(-1.0, 1.0, (int(height//6), int(width//6))).astype(np.float32)
    ext_peak2 = zoom(ext_peak_base2, (height / int(height//6), width / int(width//6)), order=3)
    
    # Mountain Type mask (smooth, very low frequency) - decides if rolling (0.0) or peaky (1.0)
    type_base = np.random.uniform(0.0, 1.0, (height//32, width//32)).astype(np.float32)
    mountain_type = zoom(type_base, (height / (height//32), width / (width//32)), order=3)
    mountain_type = np.clip(mountain_type[:height, :width], 0.0, 1.0)
    
    # Mix base noise profiles (used for rolling hills across all land tiles)
    rolling_noise = noise_roll[:height, :width] * 0.20 + noise_peak1[:height, :width] * 0.05
    peaky_noise = noise_roll[:height, :width] * 0.10 + noise_peak1[:height, :width] * 0.15 + noise_peak2[:height, :width] * 0.10
    mountain_noise = rolling_noise * (1.0 - mountain_type) + peaky_noise * mountain_type
    
    # Mix extreme noise profiles (used strictly for towering mountains, lowered amplitude)
    ext_rolling_noise = (ext_roll[:height, :width] * 0.20 + ext_peak1[:height, :width] * 0.05) * 1.2
    ext_peaky_noise = (ext_roll[:height, :width] * 0.10 + ext_peak1[:height, :width] * 0.15 + ext_peak2[:height, :width] * 0.10) * 1.2
    extreme_mountain_noise = ext_rolling_noise * (1.0 - mountain_type) + ext_peaky_noise * mountain_type
    
    # Apply standard rolling noise to all elevated land areas (counties and mountains)
    general_mask = np.clip((height_array - 0.25) / 0.25, 0.0, 1.0)
    height_array += mountain_noise * general_mask
    
    # Apply extreme towering noise strictly to mountain tiles
    height_array += extreme_mountain_noise * strict_mountain_mask
    
    # --- RIVER CARVING --- (rule 1 only; rule 2 has no trench - PLAN_RIVERS_I R0)
    if trench:
        # Create the smooth river mask
        river_array = np.array(river_img, dtype=np.float32)
        # Blur to create sloping riverbanks
        river_mask = gaussian_filter(river_array, sigma=3.0)
        # Normalize back to 0-1 since blurring a thin line reduces max intensity
        rmax = np.max(river_mask)
        if rmax > 0:
            river_mask = river_mask / rmax

        # Carve the trench: Blend the terrain height down towards sea level (0.05) based on the river mask.
        # At the center of the river (mask ~ 1.0), the terrain is pulled 85% of the way to sea level.
        # This physically cuts through hills and mountain noise.
        blend_factor = river_mask * 0.85
        height_array = height_array * (1.0 - blend_factor) + (0.05 * blend_factor)
    else:
        # Inland land (inside a County/Mountain polygon) never falls below the lowest county's
        # height, so the mountain noise cannot punch a water hole inland. A lake is no land
        # polygon and stays water; the coast is shaped by the land mask below as before.
        height_array = np.where(land_array > 0.5, np.maximum(height_array, 0.05), height_array)

    # Enforce sharp coastlines by dropping sea floor outside the land mask
    # This completely eliminates coastal gap artifacts by keeping the coastline physically pinned to the boundary!
    height_array = height_array * smooth_mask - 0.15 * (1.0 - smooth_mask)
    
    if not trench:
        height_array = _carve_river_channels_v2(
            height_array, land_array, smooth_mask, getattr(mg, "river_strokes_v2", None) or []
        )

    res_w, res_h = 1600, 900
    height_scale = 30.0 
    
    # Convert back to numpy array and multiply by height_scale
    height_data = height_array * height_scale
    
    if out_dir is None:
        from db import world_paths
        out_dir = world_paths.assets_dir()
    os.makedirs(out_dir, exist_ok=True)
    
    heightmap_path = os.path.join(out_dir, "heightmap.bin")
    with open(heightmap_path, "wb") as f:
        f.write(height_data.astype(np.float32).tobytes())
        
    print(f"Saved heightmap.bin to {heightmap_path}")
    
    print("Generating dynamic colormap...")
    color_data = np.zeros((height, width, 4), dtype=np.float32)
    
    # Earthy parchment palette based on user reference
    color_sea = np.array([100, 150, 160, 255]) # Slightly more blue
    color_grass = np.array([153, 168, 122, 255])
    color_rock = np.array([166, 145, 110, 255])
    color_high_rock = np.array([130, 105, 80, 255])
    color_snow = np.array([236, 231, 218, 255])
    
    color_data = np.zeros((height, width, 4), dtype=np.float32)
    
    h = height_array
    
    mask_sea = h < 0.0
    color_data[mask_sea] = color_sea
    
    mask_grass = (h >= 0.0) & (h < 0.12)
    color_data[mask_grass] = color_grass
    
    mask_blend1 = (h >= 0.12) & (h < 0.35)
    if np.any(mask_blend1):
        t = ((h[mask_blend1] - 0.12) / 0.23)[..., np.newaxis]
        color_data[mask_blend1] = color_grass * (1 - t) + color_rock * t
        
    mask_blend2 = (h >= 0.35) & (h < 0.60)
    if np.any(mask_blend2):
        t = ((h[mask_blend2] - 0.35) / 0.25)[..., np.newaxis]
        color_data[mask_blend2] = color_rock * (1 - t) + color_high_rock * t
        
    mask_high_rock = (h >= 0.60) & (h < 0.85)
    color_data[mask_high_rock] = color_high_rock
    
    mask_blend3 = (h >= 0.85) & (h < 0.92)
    if np.any(mask_blend3):
        t = ((h[mask_blend3] - 0.85) / 0.07)[..., np.newaxis]
        color_data[mask_blend3] = color_high_rock * (1 - t) + color_snow * t
        
    mask_snow = h >= 0.92
    color_data[mask_snow] = color_snow
            
    # Add a little noise to the colors to make them look more natural
    noise = np.random.uniform(-8, 8, (height, width, 4))
    noise[:, :, 3] = 0 # No noise on alpha
    color_data = np.clip(color_data + noise, 0, 255).astype(np.uint8)
    
    # Apply fade to a deep blue void at the map edges
    fade_margin = 75.0
    y_idx, x_idx = np.indices((height, width))
    dist_x = np.minimum(x_idx, width - 1 - x_idx)
    dist_y = np.minimum(y_idx, height - 1 - y_idx)
    dist_to_edge = np.minimum(dist_x, dist_y)
    
    fade_mask = np.clip(dist_to_edge / fade_margin, 0.0, 1.0)
    fade_mask = fade_mask * fade_mask * (3.0 - 2.0 * fade_mask) # Smoothstep easing
    fade_mask = fade_mask[..., np.newaxis]
    
    deep_water_color = np.array([20, 60, 110, 255], dtype=np.float32)
    color_data = (color_data.astype(np.float32) * fade_mask + deep_water_color * (1.0 - fade_mask)).astype(np.uint8)
    
    img = Image.fromarray(color_data, "RGBA")
    colormap_path = os.path.join(out_dir, "colormap.png")
    img.save(colormap_path)
    print(f"Saved colormap.png to {colormap_path}")

    # Generate water depth map
    print("Generating water depth map...")
    depth_array = np.array(sea_depth_img, dtype=np.float32)
    depth_array = gaussian_filter(depth_array, sigma=20)
    
    water_color_data = np.zeros((height, width, 4), dtype=np.float32)
    shallow_water = np.array([75, 175, 165, 220]) # Green blue
    deep_water = np.array([20, 60, 110, 240]) # Deep blue
    
    d = np.clip(depth_array * 2.0, 0.0, 1.0)[..., np.newaxis]
    water_color_data = shallow_water * (1 - d) + deep_water * d
            
    water_color_data = np.clip(water_color_data, 0, 255)
    
    # Apply the same fade to the water map edges
    deep_water_void = np.array([20, 60, 110, 240], dtype=np.float32)
    water_color_data = water_color_data * fade_mask + deep_water_void * (1.0 - fade_mask)
    water_color_data = water_color_data.astype(np.uint8)
    
    water_img = Image.fromarray(water_color_data, "RGBA")
    water_path = os.path.join(out_dir, "water_diffuse.png")
    water_img.save(water_path)
    print(f"Saved water_diffuse.png to {water_path}")

    # The heightfield exactly as heightmap.bin holds it (rows = y, cols = x),
    # for the POI pass to site places and read their settings by
    # (settlement-setting epic). Callers that ignore it are unaffected.
    return height_data.astype(np.float32)
