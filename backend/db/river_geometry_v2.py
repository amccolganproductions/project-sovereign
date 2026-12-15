"""Rule-2 river geometry (PLAN_RIVERS_I I-c; rewritten as Rivers fix-B).

    draw_river_network(dag, nodes_by_id, node_ordinals, shared_borders, elevation_fn,
                       width, height, seed) -> (river_edges, river_strokes)

Stems are drawn in routing order: main stems first, then tributaries, each after its parent,
so a tributary joins the parent's DRAWN line at an exact vertex. Per stem:

1. Crossings. One point on each true shared border of the route, picked by path length,
   clearance and a seeded jitter, relaxed twice against its neighbours (never a fixed midpoint).
2. Axis (the valley line). Spring -> crossings -> mouth (or confluence), each cell's piece kept
   inside its cell, then Gaussian-smoothed; wherever the smoothed line would leave the route,
   take the cells out of order or close on water / another river, it is blended back toward
   the raw line. The axis satisfies every constraint by construction.
3. Meanders, generated along the WHOLE stem, never per cell. A chain of bend apexes runs down
   the axis: half-wavelength ~6 channel widths (real meanders: 10-14 widths per wavelength;
   longer where the land falls), varied by a slow regime noise and per-bend jitter; bend
   tightness omega by the land's fall (flat -> ~1.4 rad, up to near-loops; steep -> ~0.35 rad,
   long gentle sways) times a second slow regime noise (calm glides beside active meander
   belts), per-bend jitter, an occasional tight bend, a lazier bend after a near-loop and calmer
   headwaters; sides mostly alternate. No run bends tighter than ~1.4 channel widths. Between two apexes the heading follows a skewed
   sine-generated curve (Langbein & Leopold; the skew differs per bend so loops lean), solved to
   land exactly on the next apex - so the river stays tethered to its axis with no drift.
   Each apex is clamped to the lateral room measured on the axis (route boundary, coast, drawn
   rivers, axis curvature). Amplitude tapers only at the spring, the mouth and the confluence -
   never at a county border, which the path crosses wherever its bends carry it.
4. Constraints are checked on the built path, vectorised: inside the route with its cells in
   order (each shared border crossed once; every segment, not only its vertices), wall and shore margins, clearance to drawn rivers
   (the confluence zone exempt), self clearance and X-crossings. A bend that breaks one is shrunk
   and the path rebuilt; the last rounds flatten it onto the axis.
5. Output: an exact vertex on every shared border, hop slices -> HAS_RIVER edges, widths by
   distance and flow (monotone; a tributary narrower than its parent at the join).

Determinism: local random.Random seeded from (seed, tag, node ordinal, stem id); never global
random / np.random, uuid or hash(); no iteration over unordered sets.
"""

from __future__ import annotations

import heapq
import json
import math
import random
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STEP = 2.0                     # output vertex spacing along the channel (map units)
WIDTH_MIN = 1.2                # channel full width at a spring
WIDTH_MAX = 5.2                # ... at a great river's mouth
CLEARANCE_MIN = 4.2            # centreline gap to another river: max(MIN, MULT * mean width)
CLEARANCE_WIDTH_MULT = 2.05    #   (rivers_probe imports both; it checks max(3.5, 1.5 w))
SELF_REQ_MIN = 3.8             # gap between non-adjacent limbs of one river
SELF_REQ_W = 1.7
WATER_SHORE_CLEAR = 4.2        # off Lake / Sea shores (export_terrain's coast smoothing)
MOUTH_WATER_APPROACH = 10.5    # the last stretch before a mouth is exempt from the shore rule
VALLEYS_SNAP_MARGIN = 2.2      # a confluence stays this far (arc) from the parent's hop ends
WALL_MARGIN_MIN = 2.2          # off the route's outer boundary: max(MIN, W * width)
WALL_MARGIN_W = 0.9
FALL_FLAT = 0.0024             # elevation fall per map unit: <= flat, >= steep
FALL_STEEP = 0.0135
BORDER_MARGIN_MIN = 2.2        # crossings keep off a border's tri-junction ends
BORDER_MARGIN_MAX = 8.5
BORDER_MARGIN_FRAC = 0.18
BORDER_MARGIN_MAX_FRAC = 0.28
WAVE_WIDTHS = 12.0             # down-valley meander wavelength in channel widths
WAVE_MIN = 20.0                # ... floor, so a creek's bends are not vertex noise
OMEGA_FLAT = 1.4               # bend tightness (max heading off the valley, rad) on flat land
OMEGA_STEEP = 0.35             # ... where the river falls through hills
OMEGA_MAX = 2.1                # sine-generated curves self-intersect near 2.2
REGIME_LEN = 190.0             # correlation length of the slow reach character noise
SHRINK_ROUNDS = 8


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _rng(seed: int, *keys: Any) -> random.Random:
    return random.Random(f"{int(seed)}|" + "|".join(str(k) for k in keys))


def _smoothstep(e0: float, e1: float, x):
    t = np.clip((np.asarray(x, float) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _arc(P: np.ndarray) -> np.ndarray:
    if len(P) < 2:
        return np.zeros(len(P))
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])


def _dedupe(P: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    if len(P) < 2:
        return P
    keep = np.concatenate([[True], np.hypot(*np.diff(P, axis=0).T) > eps])
    keep[-1] = True
    out = P[keep]
    if len(out) >= 2 and np.hypot(*(out[-1] - out[-2])) <= eps:
        out = np.delete(out, -2, axis=0)
    return out


def _resample(P: np.ndarray, step: float) -> np.ndarray:
    P = _dedupe(P)
    a = _arc(P)
    n = max(2, int(math.ceil(a[-1] / step)) + 1)
    s = np.linspace(0.0, a[-1], n)
    return np.stack([np.interp(s, a, P[:, 0]), np.interp(s, a, P[:, 1])], 1)


def _gauss(v: np.ndarray, sig: float) -> np.ndarray:
    """1-D Gaussian smoothing, edges padded by their end values."""
    if sig < 0.3 or len(v) < 3:
        return v.copy()
    r = int(3 * sig) + 1
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sig) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(v, (r, r), mode="edge"), k, mode="valid")


def _gauss_poly(P: np.ndarray, sig: float) -> np.ndarray:
    """Smooth an open polyline; ends padded by point reflection so they stay put and keep
    their direction."""
    n = len(P)
    sig = min(sig, (n - 1) / 3.0)
    if sig < 0.3 or n < 3:
        return P.copy()
    r = min(int(3 * sig) + 1, n - 1)
    pre = 2 * P[0] - P[1:r + 1][::-1]
    post = 2 * P[-1] - P[-r - 1:-1][::-1]
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sig) ** 2)
    k /= k.sum()
    Q = np.vstack([pre, P, post])
    out = np.stack([np.convolve(Q[:, 0], k, mode="valid"), np.convolve(Q[:, 1], k, mode="valid")], 1)
    out[0], out[-1] = P[0], P[-1]
    return out


def _req(w1, w2):
    return np.maximum(CLEARANCE_MIN, CLEARANCE_WIDTH_MULT * 0.5 * (np.asarray(w1) + np.asarray(w2)))


def _seg_point_dist(P: np.ndarray, A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """(n, m) distances from points P to segments A[k]-B[k]."""
    AB = B - A
    L2 = np.einsum("ij,ij->i", AB, AB)
    L2s = np.where(L2 > 1e-12, L2, 1.0)
    AP = P[:, None, :] - A[None, :, :]
    t = np.clip(np.einsum("nmk,mk->nm", AP, AB) / L2s, 0.0, 1.0)
    dx = AP[..., 0] - t * AB[None, :, 0]
    dy = AP[..., 1] - t * AB[None, :, 1]
    return np.hypot(dx, dy)


def _seg_cross(A1, B1, A2, B2) -> np.ndarray:
    """(n, m) True where segment A1[i]B1[i] meets A2[j]B2[j] (touching included)."""
    d1 = B1 - A1
    d2 = B2 - A2

    def cr(ux, uy, vx, vy):
        return ux * vy - uy * vx

    o1 = cr(d1[:, None, 0], d1[:, None, 1], A2[None, :, 0] - A1[:, None, 0], A2[None, :, 1] - A1[:, None, 1])
    o2 = cr(d1[:, None, 0], d1[:, None, 1], B2[None, :, 0] - A1[:, None, 0], B2[None, :, 1] - A1[:, None, 1])
    o3 = cr(d2[None, :, 0], d2[None, :, 1], A1[:, None, 0] - A2[None, :, 0], A1[:, None, 1] - A2[None, :, 1])
    o4 = cr(d2[None, :, 0], d2[None, :, 1], B1[:, None, 0] - A2[None, :, 0], B1[:, None, 1] - A2[None, :, 1])
    hit = (o1 * o2 <= 0) & (o3 * o4 <= 0)
    collinear = (o1 == 0) & (o2 == 0)
    if collinear.any():  # collinear pairs only count when their extents overlap
        lo1 = np.minimum(A1, B1)[:, None, :]
        hi1 = np.maximum(A1, B1)[:, None, :]
        lo2 = np.minimum(A2, B2)[None, :, :]
        hi2 = np.maximum(A2, B2)[None, :, :]
        overlap = np.all((lo1 <= hi2) & (lo2 <= hi1), axis=-1)
        hit = np.where(collinear, overlap, hit)
    return hit


def _ray_hits(O: np.ndarray, D: np.ndarray, E0: np.ndarray, E1: np.ndarray) -> np.ndarray:
    """(k, m) distance along ray O[k] + t D[k] to segment E0[j]E1[j]; inf where it misses."""
    e = E1 - E0
    den = D[:, None, 0] * e[None, :, 1] - D[:, None, 1] * e[None, :, 0]
    wx = E0[None, :, 0] - O[:, None, 0]
    wy = E0[None, :, 1] - O[:, None, 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (wx * e[None, :, 1] - wy * e[None, :, 0]) / den
        u = (wx * D[:, None, 1] - wy * D[:, None, 0]) / den
    ok = (np.abs(den) > 1e-12) & (t > 1e-9) & (u >= 0.0) & (u <= 1.0)
    return np.where(ok, t, np.inf)


def _as_line(g: Any) -> Optional[LineString]:
    """The longest merged LineString of a border geometry."""
    if g is None or g.is_empty:
        return None
    if g.geom_type == "LineString":
        return g if g.length > 1e-6 else None
    lines = [ln for ln in (_as_line(p) for p in getattr(g, "geoms", ())) if ln is not None]
    if not lines:
        return None
    m = linemerge(lines) if len(lines) > 1 else lines[0]
    if m.geom_type == "LineString":
        return m
    return max(m.geoms, key=lambda q: q.length)


def _attr(node: Any, name: str, default: Any = None) -> Any:
    return node.get(name, default) if isinstance(node, dict) else getattr(node, name, default)


def _node_poly(node: Any) -> Optional[Polygon]:
    p = _attr(node, "shapely_poly")
    if p is None:
        raw = _attr(node, "polygon")
        if isinstance(raw, str) and raw:
            rings = json.loads(raw)
            p = Polygon(rings[0]) if rings and rings[0] else None
    return p


def _node_elev(node: Any) -> float:
    v = _attr(node, "elevation")
    return 0.0 if v is None else max(0.0, float(v))   # Sea is negative: a coast is level 0


def _node_type(node: Any) -> str:
    return str(_attr(node, "node_type") or _attr(node, "type") or "")


# ---------------------------------------------------------------------------
# Sine-generated bend table: heading psi(u) = omega * sin(pi * warp(u, beta)) over one
# apex-to-apex run of unit arc; R = lateral / down-valley gain. beta != 0 skews the run (the
# steepest crossing moves up or down stream) with a finite-slope warp, so no curvature spike.
# ---------------------------------------------------------------------------

def _warp(u, beta):
    return u + beta * u * (1.0 - u)


_TABLE: Optional[Tuple[np.ndarray, ...]] = None


def _table() -> Tuple[np.ndarray, ...]:
    """(omega grid, beta grid, R = lateral/down-valley gain, K = peak curvature x down-valley
    run length); R is made monotone in omega so it can be inverted."""
    global _TABLE
    if _TABLE is None:
        om = np.linspace(0.0, OMEGA_MAX, 211)
        be = np.linspace(-0.6, 0.6, 13)
        u = (np.arange(96) + 0.5) / 96
        psi = om[:, None, None] * np.sin(np.pi * _warp(u[None, None, :], be[None, :, None]))
        X = np.cos(psi).mean(-1)
        R = np.maximum.accumulate(np.sin(psi).mean(-1) / X, axis=0)
        K = np.pi * om[:, None] * (1.0 + np.abs(be))[None, :] * X
        _TABLE = (om, be, R, K)
    return _TABLE


def _beta_col(b: float) -> int:
    return int(np.argmin(np.abs(_table()[1] - b)))


def _omega_for(r: float, b: float) -> float:
    om, _, R, _ = _table()
    return float(np.interp(r, R[:, _beta_col(b)], om))


def _ratio(omega: float, b: float = 0.0) -> float:
    om, _, R, _ = _table()
    return float(np.interp(omega, om, R[:, _beta_col(b)]))


def _max_ratio(dx: float, b: float, r_min: float) -> float:
    """Largest lateral/down-valley gain a run of length dx may take: omega within OMEGA_MAX and
    the bend's tightest radius at least r_min."""
    om, _, R, K = _table()
    c = _beta_col(b)
    over = np.nonzero(K[:, c] > dx / r_min)[0]
    j = (over[0] - 1) if len(over) else len(om) - 1
    return 0.95 * float(R[max(0, j), c])


# ---------------------------------------------------------------------------
# Shared indexes: cells, water, drawn rivers
# ---------------------------------------------------------------------------

class _Cell:
    __slots__ = ("poly", "cover", "diam", "rep", "ntype", "elev", "xy")

    def __init__(self, poly: Polygon, node: Any):
        self.poly = poly
        self.cover = poly.buffer(1e-6)
        shapely.prepare(poly)
        shapely.prepare(self.cover)
        self.diam = math.sqrt(max(1.0, poly.area) * 4.0 / math.pi)
        rp = poly.representative_point()
        self.rep = np.array([rp.x, rp.y])
        self.ntype = _node_type(node)
        self.elev = _node_elev(node)
        self.xy = np.array([float(_attr(node, "x")), float(_attr(node, "y"))])


class _Water:
    """Lake and Sea polygons (one STRtree, built once)."""

    def __init__(self, nodes_by_id: Dict[str, Any]):
        self.ids: List[str] = []
        self.polys: List[Any] = []
        for nid, node in nodes_by_id.items():
            if _node_type(node) in ("Sea", "Lake"):
                p = _node_poly(node)
                if p is not None and not p.is_empty:
                    self.ids.append(nid)
                    self.polys.append(p)
        self.tree = STRtree(self.polys) if self.polys else None

    def local(self, bounds, exclude: Optional[str] = None):
        if self.tree is None:
            return None
        hits = sorted(int(i) for i in self.tree.query(box(*bounds)))
        geoms = [self.polys[i] for i in hits if self.ids[i] != exclude]
        if not geoms:
            return None
        g = unary_union(geoms)
        shapely.prepare(g)
        return g


class _Drawn:
    """Every drawn stroke, kept as numpy segment arrays (concatenated lazily)."""

    def __init__(self):
        self.rec: Dict[int, Dict[str, Any]] = {}
        self._cat: Optional[Dict[str, np.ndarray]] = None

    def put(self, sid: int, rec: Dict[str, Any]) -> None:
        self.rec[sid] = rec
        self._cat = None

    def segs(self) -> Optional[Dict[str, np.ndarray]]:
        if self._cat is None and self.rec:
            parts = []
            for sid, r in self.rec.items():
                P, W = r["P"], r["W"]
                a = _arc(P)
                parts.append(dict(A=P[:-1], B=P[1:], w=0.5 * (W[:-1] + W[1:]),
                                  sid=np.full(len(P) - 1, sid), to_end=a[-1] - 0.5 * (a[:-1] + a[1:])))
            self._cat = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        return self._cat

    def local(self, bounds, pad: float) -> Optional[Dict[str, np.ndarray]]:
        S = self.segs()
        if S is None:
            return None
        x0, y0, x1, y1 = bounds
        lo = np.minimum(S["A"], S["B"])
        hi = np.maximum(S["A"], S["B"])
        m = (hi[:, 0] >= x0 - pad) & (lo[:, 0] <= x1 + pad) & (hi[:, 1] >= y0 - pad) & (lo[:, 1] <= y1 + pad)
        if not m.any():
            return None
        return {k: v[m] for k, v in S.items()}


class _Route:
    """One stem's land cells: their union, its boundary edges (coast-flagged), cell lookup."""

    def __init__(self, cells: List[_Cell], water_geom: Any):
        self.cells = cells
        self.union = unary_union([c.poly for c in cells])
        self.bnd = self.union.boundary
        shapely.prepare(self.bnd)
        rings = [np.asarray(ls.coords) for ls in getattr(self.bnd, "geoms", [self.bnd])]
        self.E0 = np.concatenate([r[:-1] for r in rings])
        self.E1 = np.concatenate([r[1:] for r in rings])
        self.coast = np.zeros(len(self.E0), bool)
        if water_geom is not None:
            mid = shapely.points(0.5 * (self.E0 + self.E1))
            self.coast = shapely.distance(mid, water_geom) < 0.75
        self.cb = np.array([c.poly.bounds for c in cells])
        self.bounds = self.union.bounds
        self.cover = self.union.buffer(1e-3)    # rivers_probe's containment tolerance
        shapely.prepare(self.cover)

    def seg_out(self, P: np.ndarray) -> np.ndarray:
        """Vertices at either end of a segment that leaves the route. A check on the vertices
        alone let a smoothed 2-unit chord cut a concave route corner or a neighbour's corner at a
        tri-junction (sweep 11-20: 5 of 96 maps, 0.05-0.77 units outside)."""
        bad = np.zeros(len(P), bool)
        if len(P) >= 2:
            out = ~shapely.covers(self.cover, shapely.linestrings(np.stack([P[:-1], P[1:]], 1)))
            bad[:-1] |= out
            bad[1:] |= out
        return bad

    def index(self, P: np.ndarray) -> np.ndarray:
        idx = np.full(len(P), -1)
        x, y = P[:, 0], P[:, 1]
        for i, c in enumerate(self.cells):
            b = self.cb[i]
            m = (idx < 0) & (x >= b[0]) & (x <= b[2]) & (y >= b[1]) & (y <= b[3])
            if m.any():
                ins = shapely.contains_xy(c.poly, x[m], y[m])
                sub = np.nonzero(m)[0]
                idx[sub[ins]] = i
        return idx

    def bdist(self, P: np.ndarray) -> np.ndarray:
        return shapely.distance(shapely.points(P), self.bnd)


# ---------------------------------------------------------------------------
# Stem context: everything the checks need, gathered once per stem
# ---------------------------------------------------------------------------

class _Ctx:
    def __init__(self, route: _Route, water_geom, drawn_loc, is_main: bool, conf: Optional[np.ndarray],
                 parent_sid: Optional[int], sib_conf: Dict[int, np.ndarray]):
        self.route, self.water, self.is_main, self.conf = route, water_geom, is_main, conf
        self.dl = drawn_loc
        if drawn_loc is not None and conf is not None:
            sid = drawn_loc["sid"]
            mid = 0.5 * (drawn_loc["A"] + drawn_loc["B"])
            self.mid_d = np.hypot(mid[:, 0] - conf[0], mid[:, 1] - conf[1])
            self.is_par = sid == parent_sid
            cd = np.full(len(sid), np.inf)
            cd[self.is_par] = 0.0
            for s, cxy in sib_conf.items():
                cd[sid == s] = float(np.hypot(*(cxy - conf)))
            self.conf_d = cd

    def drawn_check(self, P: np.ndarray, w: np.ndarray, to_end: np.ndarray):
        """Per-vertex clearance slack (min over drawn segments of distance - required gap) and
        per-vertex X-crossing flags inside the confluence zone."""
        n = len(P)
        dl = self.dl
        if dl is None:
            return np.full(n, np.inf), np.zeros(n, bool)
        D = _seg_point_dist(P, dl["A"], dl["B"])
        req = _req(w[:, None], dl["w"][None, :])
        slack = D - req
        cross = np.zeros(n, bool)
        if self.conf is not None:
            ex = 0.9 * np.maximum(12.0, 3.0 * req)
            dv = np.hypot(P[:, 0] - self.conf[0], P[:, 1] - self.conf[1])
            zone = ((to_end[:, None] <= ex) & (dv[:, None] <= ex) & (self.conf_d[None, :] <= ex)
                    & (self.mid_d[None, :] <= ex) & (self.is_par[None, :] | (dl["to_end"][None, :] <= ex)))
            slack = np.where(zone, np.inf, slack)
            fl = (self.conf_d < np.inf) & (self.mid_d <= 40.0)
            if fl.any() and n > 2:
                X = _seg_cross(P[:-2], P[1:-1], dl["A"][fl], dl["B"][fl]).any(1)   # last seg ends ON the parent
                cross[:-2] |= X
                cross[1:-1] |= X
        return slack.min(1), cross


def _self_bad(P: np.ndarray, w: np.ndarray, arc: np.ndarray) -> np.ndarray:
    """Vertices in a self X-crossing or closer than the self gap to a far limb of the river."""
    n = len(P)
    bad = np.zeros(n, bool)
    if n < 4:
        return bad
    A, B = P[:-1], P[1:]
    ws = 0.5 * (w[:-1] + w[1:])
    D = _seg_point_dist(P, A, B)
    sep = np.minimum(np.abs(arc[:, None] - arc[None, :-1]), np.abs(arc[:, None] - arc[None, 1:]))
    wa = 0.5 * (w[:, None] + ws[None, :])
    req = np.maximum(SELF_REQ_MIN, SELF_REQ_W * wa)
    win = np.maximum(14.0, 2.5 * np.maximum(CLEARANCE_MIN, CLEARANCE_WIDTH_MULT * wa)) - 2.0
    near = (sep >= win) & (D < req)
    bad |= near.any(1)
    si = np.nonzero(near.any(0))[0]
    bad[si] = True
    bad[si + 1] = True
    X = _seg_cross(A, B, A, B)
    ii, jj = np.nonzero(X)
    far = np.abs(ii - jj) >= 2
    for k in np.concatenate([ii[far], ii[far] + 1, jj[far], jj[far] + 1]):
        bad[k] = True
    return bad


def _metrics(P: np.ndarray, w: np.ndarray, ctx: _Ctx, self_check: bool) -> Dict[str, np.ndarray]:
    arc = _arc(P)
    to_end = arc[-1] - arc
    dd, xc = ctx.drawn_check(P, w, to_end)
    wd = shapely.distance(shapely.points(P), ctx.water) if ctx.water is not None else np.full(len(P), np.inf)
    return dict(idx=ctx.route.index(P), bd=ctx.route.bdist(P), wd=wd, dd=dd, xc=xc, to_end=to_end,
                sb=_self_bad(P, w, arc) if self_check else np.zeros(len(P), bool), so=ctx.route.seg_out(P))


def _bad(m: Dict[str, np.ndarray], thr_b, thr_w, thr_d, ctx: _Ctx, n_land: int) -> np.ndarray:
    idx = m["idx"].copy()
    if ctx.is_main:
        idx[-1] = n_land - 1           # the mouth vertex sits on the coast
    ok = idx >= 0
    run = np.maximum.accumulate(np.where(ok, idx, -1))
    prev = np.concatenate([[0], run[:-1]])
    bad = ~ok | (ok & (idx < run)) | (ok & (idx - prev > 1))
    if ok[0] and idx[0] != 0:
        bad[0] = True
    tail = (m["to_end"] <= MOUTH_WATER_APPROACH + 1.5) if ctx.is_main else np.zeros(len(idx), bool)
    bad |= (m["bd"] < thr_b - 1e-9) & ~tail
    bad |= (m["wd"] < thr_w - 1e-9) & ~tail
    bad |= m["dd"] < thr_d - 1e-9
    bad |= m["sb"] | m["xc"] | m["so"]
    return bad


# ---------------------------------------------------------------------------
# Widths
# ---------------------------------------------------------------------------

def _flow_per_vertex(n: int, hb: Sequence[int], cids: Sequence[str], flow: Dict[str, Any]) -> np.ndarray:
    f = np.ones(n)
    for h in range(len(hb) - 1):
        i0, i1 = hb[h], hb[h + 1]
        fu = float(max(1, int(flow.get(cids[min(h, len(cids) - 1)], 1))))
        fv = float(max(fu, int(flow.get(cids[min(h + 1, len(cids) - 1)], fu))))
        k = np.arange(i0, min(n, i1 + 1))
        f[k] = fu + (fv - fu) * (k - i0) / max(1, i1 - i0)
    return f


def _widths(arc: np.ndarray, flowv: np.ndarray, cap: Optional[float]) -> np.ndarray:
    """Full channel width: grows with distance from the spring and with flow; monotone."""
    q = np.minimum(1.0, 0.55 * np.minimum(1.0, arc / 460.0) ** 0.70
                   + 0.45 * np.clip((flowv - 1.0) / 18.0, 0.0, 1.0) ** 0.65)
    w = WIDTH_MIN + (WIDTH_MAX - WIDTH_MIN) * q
    if cap is not None:
        w = np.minimum(w, max(WIDTH_MIN, 0.94 * cap))
    if len(w) > 2:
        w = np.convolve(np.pad(w, (4, 4), mode="edge"), np.ones(9) / 9.0, mode="valid")
    return np.maximum.accumulate(np.clip(w, WIDTH_MIN, WIDTH_MAX))


def _hb_from_idx(idx: np.ndarray, n_hops: int) -> List[int]:
    """Approximate hop bounds (first vertex of each next cell) from a cell index per vertex."""
    run = np.maximum.accumulate(np.where(idx >= 0, idx, 0))
    hb = [0]
    for h in range(1, n_hops):
        j = np.nonzero(run >= h)[0]
        hb.append(int(j[0]) if len(j) else len(idx) - 1)
    hb.append(len(idx) - 1)
    return hb


# ---------------------------------------------------------------------------
# Spring, crossings, confluence
# ---------------------------------------------------------------------------

def _min_dist_drawn(Q: np.ndarray, dl, skip_sid: Optional[int] = None) -> np.ndarray:
    if dl is None:
        return np.full(len(Q), np.inf)
    m = np.ones(len(dl["A"]), bool) if skip_sid is None else dl["sid"] != skip_sid
    if not m.any():
        return np.full(len(Q), np.inf)
    return _seg_point_dist(Q, dl["A"][m], dl["B"][m]).min(1)


def _spring(cell: _Cell, exit_border: LineString, elevation_fn, dl, water_geom, rng) -> np.ndarray:
    """A high, interior spring, a comfortable run back from the exit border, clear of water and
    other rivers."""
    x0, y0, x1, y1 = cell.poly.bounds
    pts = [cell.rep, cell.xy]
    tries = 0
    while len(pts) < 24 and tries < 160:
        tries += 1
        q = np.array([rng.uniform(x0, x1), rng.uniform(y0, y1)])
        if shapely.contains_xy(cell.poly, q[0], q[1]):
            pts.append(q)
    Q = np.array(pts)
    inside = shapely.contains_xy(cell.poly, Q[:, 0], Q[:, 1])
    gq = shapely.points(Q)
    d_wall = shapely.distance(gq, cell.poly.boundary)
    d_exit = shapely.distance(gq, exit_border)
    d_draw = _min_dist_drawn(Q, dl)
    d_wat = shapely.distance(gq, water_geom) if water_geom is not None else np.full(len(Q), np.inf)
    elev = np.array([float(elevation_fn(float(q[0]), float(q[1]))) for q in Q])
    ideal = float(np.clip(0.45 * cell.diam, 10.0, 55.0))
    score = (14.0 * elev + 0.8 * np.minimum(d_wall, min(max(3.5, 0.14 * cell.diam), 14.0))
             - 0.25 * np.abs(d_exit - ideal) - 25.0 * np.maximum(0.0, 4.0 - d_exit)
             - 200.0 * np.maximum(0.0, CLEARANCE_MIN + 3.0 - d_draw)
             - 180.0 * np.maximum(0.0, WATER_SHORE_CLEAR + 1.0 - d_wat)
             - 60.0 * np.maximum(0.0, 3.0 - d_wall) - 1e6 * ~inside)
    return Q[int(np.argmax(score))].copy()


def _border_cands(border: LineString, map_box: Polygon, k: int = 11) -> Tuple[np.ndarray, np.ndarray]:
    """Candidate crossing points on a border, kept off its tri-junction ends; and each one's
    distance from the border's middle."""
    L = border.length
    mg = min(L * BORDER_MARGIN_MAX_FRAC, max(BORDER_MARGIN_MIN, min(BORDER_MARGIN_MAX, L * BORDER_MARGIN_FRAC)))
    s = np.linspace(mg, L - mg, k) if L - 2 * mg > 1e-6 else np.array([0.5 * L])
    pts = np.array([[p.x, p.y] for p in border.interpolate(s)])
    ok = shapely.contains_xy(map_box, pts[:, 0], pts[:, 1])
    if not ok.any():
        ok = np.arange(len(pts)) == len(pts) // 2
    return pts[ok], np.abs(s - 0.5 * L)[ok]


def _crossings(start: np.ndarray, end_hint: np.ndarray, borders: List[LineString], cells: List[_Cell],
               map_box, dl, water_geoms: List[Any], rng) -> List[np.ndarray]:
    """One point per shared border: short through-path, clear of water and drawn rivers, with a
    seeded jitter so crossings never sit at a fixed midpoint. Greedy, then relaxed twice."""
    n = len(borders)
    cands, pen = [], []
    for i, b in enumerate(borders):
        C, off_mid = _border_cands(b, map_box)
        # jitter, and a mild pull off the ends (a shortest path would hug the inside corners)
        p = np.array([rng.uniform(0.0, 0.2) * cells[i].diam for _ in range(len(C))]) + 0.35 * off_mid
        p += 300.0 * np.maximum(0.0, CLEARANCE_MIN + 2.05 * 3.0 - _min_dist_drawn(C, dl))
        if water_geoms[i] is not None:
            p += 200.0 * np.maximum(0.0, WATER_SHORE_CLEAR + 1.0 - shapely.distance(shapely.points(C), water_geoms[i]))
        cands.append(C)
        pen.append(p)

    def pick(i: int, prev: np.ndarray, nxt: np.ndarray) -> np.ndarray:
        C = cands[i]
        cost = np.hypot(*(C - prev).T) + np.hypot(*(C - nxt).T) + pen[i]
        return C[int(np.argmin(cost))]

    nxt_hint = [cells[i + 1].rep if i + 1 < n else end_hint for i in range(n)]
    out: List[np.ndarray] = []
    prev = start
    for i in range(n):
        out.append(pick(i, prev, nxt_hint[i]))
        prev = out[-1]
    for _ in range(2):
        for i in range(n):
            out[i] = pick(i, start if i == 0 else out[i - 1], end_hint if i == n - 1 else out[i + 1])
    return out


def _confluence(par: Dict[str, Any], k0: int, k1: int, cell: _Cell, c: np.ndarray, dl, used: List[np.ndarray],
                w_trib: float, rng):
    """Where a tributary joins its drawn parent inside the confluence cell: a point on the
    parent's line, reached by an approach leg (G -> Q) that meets the parent at 55-85 degrees
    pointing downstream, inside the cell and crossing nothing. Returns (Q, seg index, G or None)."""
    Pp = par["P"]
    a = _arc(Pp)
    s_lo, s_hi = a[k0] + VALLEYS_SNAP_MARGIN + 0.5, a[k1] - VALLEYS_SNAP_MARGIN - 0.5
    if s_hi < s_lo:
        s_lo = s_hi = 0.5 * (a[k0] + a[k1])
    S = np.linspace(s_lo, s_hi, int(np.clip((s_hi - s_lo) / 2.0, 1, 40)) + 1)
    Q = np.stack([np.interp(S, a, Pp[:, 0]), np.interp(S, a, Pp[:, 1])], 1)
    seg = np.clip(np.searchsorted(a, S, side="right") - 1, 0, len(Pp) - 2)
    T = Pp[seg + 1] - Pp[seg]
    T /= np.maximum(1e-9, np.hypot(*T.T))[:, None]
    w_par = float(np.interp(s_lo, a, par["W"]))
    gap = 2.5 * float(_req(w_trib, w_par))
    proj = int(np.argmin(np.hypot(*(Q - c).T)))
    s_c = S[proj]                       # joining downstream of the entry reads natural
    best, best_cost = None, np.inf
    other = None if dl is None else dl["sid"] != par["sid"]
    for j in range(len(S)):
        q = Q[j]
        if used and min(float(np.hypot(*(q - u))) for u in used) < gap:
            continue
        t = T[j]
        nrm = np.array([-t[1], t[0]])
        side = 1.0 if float(np.dot(c - q, nrm)) >= 0 else -1.0
        Dq = float(np.hypot(*(c - q)))
        for th in (55.0, 70.0, 85.0):
            r = math.radians(th + rng.uniform(-6.0, 6.0))
            u = math.cos(r) * t - side * math.sin(r) * nrm
            for frac in (0.32, 0.2):
                d = float(np.clip(frac * Dq, 4.0, 11.0))
                G = q - d * u
                leg = LineString([c, G, q])
                if not cell.cover.covers(leg) or cell.poly.boundary.distance(LineString([G, q])) < 1.5:
                    continue
                if dl is not None:
                    L1 = np.array([c, G])
                    L2 = np.array([G, q])
                    hit1 = _seg_cross(L1[:1], L1[1:], dl["A"], dl["B"])[0]
                    near_q = np.hypot(*(0.5 * (dl["A"] + dl["B"]) - q).T) < 3.0
                    hit2 = _seg_cross(L2[:1], L2[1:], dl["A"], dl["B"])[0] & ~((dl["sid"] == par["sid"]) & near_q)
                    if hit1.any() or hit2.any():
                        continue
                    samp = np.linspace(c, G, max(2, int(np.hypot(*(G - c)) / 2.0) + 1))
                    if other is not None and other.any():
                        dmin = _seg_point_dist(samp, dl["A"][other], dl["B"][other]).min()
                        if dmin < float(_req(w_trib, WIDTH_MAX)):
                            continue
                cost = (Dq + d * 0.3 + 0.08 * max(0.0, s_c - S[j]) ** 1.0
                        + 2.0 * abs(th - 65.0) / 10.0 + rng.uniform(0.0, 3.0))
                if cost < best_cost:
                    best, best_cost = (q, int(seg[j]), G), cost
    if best is None:   # nearest point of the slice: the leg to it never crosses the parent
        j = int(proj)
        best = (Q[j], int(seg[j]), None)
    return best


def _insert_vertex(rec: Dict[str, Any], seg: int, q: np.ndarray) -> int:
    """Put q on the drawn stroke as a vertex (inside segment `seg`); returns its index."""
    P = rec["P"]
    for k in (seg, seg + 1):
        if float(np.hypot(*(P[k] - q))) < 1e-6:
            return k
    t = float(np.hypot(*(q - P[seg])) / max(1e-9, np.hypot(*(P[seg + 1] - P[seg]))))
    wq = rec["W"][seg] + t * (rec["W"][seg + 1] - rec["W"][seg])
    rec["P"] = np.insert(P, seg + 1, q, axis=0)
    rec["W"] = np.insert(rec["W"], seg + 1, wq)
    rec["hb"] = [h + 1 if h > seg else h for h in rec["hb"]]
    return seg + 1


# ---------------------------------------------------------------------------
# Axis
# ---------------------------------------------------------------------------

def _interior_path(cell: _Cell, a: np.ndarray, b: np.ndarray, water: Any = None) -> List[np.ndarray]:
    """Points after `a` up to `b` whose legs all lie inside the cell (straight when it can be),
    and keep off Lake / Sea shores - the raw line is the axis's fallback, so every later check
    relaxes the shore rule to the raw line's own gap. A straight leg that merely stayed in its
    cell grazed a bay at 0.19 units (sweep 11-20, seed 84): the bed read the sea texels there,
    and the inland bed, floored above the water, then had to climb (0.265 uphill). When no leg
    keeps the gap, the cell-only path is kept, as before."""
    leg = LineString([a, b])
    need = 0.0
    if water is not None:
        need = 0.75 * min(WATER_SHORE_CLEAR, float(shapely.distance(shapely.points(a), water)),
                          float(shapely.distance(shapely.points(b), water)))
    if need > 1e-6:
        if cell.cover.covers(leg) and float(shapely.distance(leg, water)) >= need:
            return [b]
        for inset in (min(3.0, 0.08 * cell.diam), 0.3):
            path = _visibility_path(cell, a, b, inset, water, need)
            if path is not None:
                return path
    if cell.cover.covers(leg):
        return [b]
    for inset in (min(3.0, 0.08 * cell.diam), 0.3):
        path = _visibility_path(cell, a, b, inset)
        if path is not None:
            return path
    return [cell.rep, b]


def _visibility_path(cell: _Cell, a: np.ndarray, b: np.ndarray, inset: float,
                     water: Any = None, need: float = 0.0) -> Optional[List[np.ndarray]]:
    """Shortest a -> b path over an inset ring of the cell plus an interior grid (Dijkstra);
    with `water`, every node and leg keeps `need` off it."""
    inner = cell.poly.buffer(-inset)
    if water is not None:
        inner = inner.difference(water.buffer(need + 0.35))   # + the ring's simplify tolerance
    parts = [g for g in getattr(inner, "geoms", [inner]) if g.geom_type == "Polygon" and not g.is_empty]
    ring: List[np.ndarray] = []
    for g in parts:
        r = np.asarray(g.exterior.simplify(0.3).coords)[:-1]
        ring += list(r[:: max(1, len(r) // 48)])
    x0, y0, x1, y1 = cell.poly.bounds
    gx, gy = np.meshgrid(np.linspace(x0, x1, 9)[1:-1], np.linspace(y0, y1, 9)[1:-1])
    gin = shapely.contains_xy(cell.poly, gx.ravel(), gy.ravel())
    grid = np.stack([gx.ravel()[gin], gy.ravel()[gin]], 1)
    if water is not None and len(grid):
        grid = grid[shapely.distance(shapely.points(grid), water) >= need]
    nodes = [a] + ring + list(grid) + [cell.rep, b]
    n = len(nodes)
    vis: Dict[Tuple[int, int], bool] = {}

    def ok(i: int, j: int) -> bool:
        key = (min(i, j), max(i, j))
        if key not in vis:
            ln = LineString([nodes[i], nodes[j]])
            vis[key] = bool(cell.cover.covers(ln)) and (water is None or float(shapely.distance(ln, water)) >= need)
        return vis[key]

    dist = [math.inf] * n
    prev = [-1] * n
    dist[0] = 0.0
    pq = [(0.0, 0)]
    while pq:
        d, i = heapq.heappop(pq)
        if d > dist[i] or i == n - 1:
            continue
        for j in range(1, n):
            if j != i and ok(i, j):
                nd = d + float(np.hypot(*(nodes[j] - nodes[i])))
                if nd < dist[j] - 1e-12:
                    dist[j], prev[j] = nd, i
                    heapq.heappush(pq, (nd, j))
    if prev[n - 1] < 0:
        return None
    path, k = [], n - 1
    while k > 0:
        path.append(nodes[k])
        k = prev[k]
    return path[::-1]


def _smooth_axis(R: np.ndarray, sig_pts: float, measure: Callable[[np.ndarray], Dict[str, np.ndarray]],
                 thr: Callable[..., np.ndarray]) -> np.ndarray:
    """Gaussian-smoothed axis, blended back toward the raw line R wherever smoothing would break
    a constraint (thr returns the bad mask). R itself is valid, so this always ends valid."""
    S = _gauss_poly(R, sig_pts)
    alpha = np.ones(len(R))
    dil = max(2, int(round(sig_pts)))
    C = R
    for it in range(7):
        C = R + alpha[:, None] * (S - R)
        bad = thr(measure(C))
        if not bad.any():
            break
        badd = np.convolve(bad.astype(float), np.ones(2 * dil + 1), mode="same") > 0
        alpha = np.where(badd, alpha * (0.0 if it >= 4 else 0.4), alpha)
        if it < 4:
            alpha = np.minimum(alpha, _gauss(alpha, 2.0))
    else:
        C = R
    for _ in range(4):           # round off whatever corners the blend-back left, where allowed
        S2 = _gauss_poly(C, 1.5)
        bad = np.convolve(thr(measure(S2), True).astype(float), np.ones(5), mode="same") > 0
        if bad.all():
            break
        C2 = np.where(bad[:, None], C, S2)
        if thr(measure(C2), True).any():
            break
        C = C2
    return C


# ---------------------------------------------------------------------------
# Meander chain
# ---------------------------------------------------------------------------

def _noise(x: np.ndarray, tab: Sequence[float], period: float) -> np.ndarray:
    u = np.asarray(x, float) / period
    i = np.floor(u).astype(int)
    f = u - i
    t = f * f * (3.0 - 2.0 * f)
    tb = np.asarray(tab)
    return tb[i % len(tb)] + (tb[(i + 1) % len(tb)] - tb[i % len(tb)]) * t


def _chain(Lx: float, s_ax: np.ndarray, flat: np.ndarray, w_ax: np.ndarray, end_taper: float, rng):
    """Bend apexes along the axis: positions X, signed target offsets Y (before room clamp), and a
    skew beta per apex-to-apex run."""
    t_om = [rng.uniform(-1.0, 1.0) for _ in range(64)]
    t_om2 = [rng.uniform(-1.0, 1.0) for _ in range(64)]
    t_wl = [rng.uniform(-1.0, 1.0) for _ in range(64)]
    off = rng.uniform(0.0, 64.0)
    X = [0.0]
    while True:
        x = X[-1]
        w = float(np.interp(x, s_ax, w_ax))
        steep = 1.0 - float(np.interp(x, s_ax, flat))     # a falling river follows its valley in long sways
        lam = (max(WAVE_MIN, WAVE_WIDTHS * w) * (1.0 + 0.7 * steep)
               * math.exp(0.45 * float(_noise(x + off * REGIME_LEN, t_wl, 1.3 * REGIME_LEN))))
        h = 0.5 * lam * math.exp(max(-0.45, min(0.5, rng.gauss(0.0, 0.25))))
        if x + 1.5 * h >= Lx:
            break
        X.append(x + h)
    if len(X) >= 2 and Lx - X[-1] < 0.35 * (X[-1] - X[-2]):
        X.pop()
    X.append(Lx)
    X = np.array(X)
    nA = len(X)
    Y = np.zeros(nA)
    beta = np.array([rng.uniform(-0.25, 0.45) for _ in range(max(1, nA - 1))])
    side = 1.0 if rng.random() < 0.5 else -1.0
    lam0 = max(WAVE_MIN, WAVE_WIDTHS * float(w_ax[0]))
    env = _smoothstep(0.0, 0.6 * lam0, X) * _smoothstep(0.0, end_taper, Lx - X)
    reg = 0.8 + 0.7 * (0.7 * _noise(X + off, t_om, REGIME_LEN) + 0.3 * _noise(X + 3 * off, t_om2, 0.37 * REGIME_LEN))
    om_prev = 0.0
    for k in range(1, nA - 1):
        f = float(np.interp(X[k], s_ax, flat))
        om = (OMEGA_STEEP + (OMEGA_FLAT - OMEGA_STEEP) * f ** 1.3) * float(reg[k])
        om *= 0.6 + 0.4 * float(_smoothstep(0.0, 80.0, X[k]))      # headwater creeks wander less
        om *= math.exp(max(-0.7, min(0.6, rng.gauss(0.0, 0.28))))
        if rng.random() < 0.1:
            om *= 1.45                         # an occasional tight bend
        if om_prev > 1.6:
            om *= 0.6                          # a near-loop is followed by a lazier bend, not a coil
        om = min(OMEGA_MAX, max(0.02, om))
        om_prev = om
        half = 0.5 * (X[k + 1] - X[k - 1])
        if rng.random() < 0.86 or k == 1:
            side = -side
        Y[k] = side * 0.5 * _ratio(om) * half * float(env[k])
    return X, Y, beta


def _cap_chain(X: np.ndarray, Y: np.ndarray, beta: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Scale apex pairs down until no run needs omega beyond OMEGA_MAX or bends tighter than
    ~1.4 channel widths (w: width at each run)."""
    Y = Y.copy()
    caps = [_max_ratio(X[k + 1] - X[k], beta[k], max(2.2, 1.4 * w[k])) * (X[k + 1] - X[k])
            for k in range(len(X) - 1)]
    for _ in range(4):
        changed = False
        for k in range(len(X) - 1):
            cap = caps[k]
            dy = abs(Y[k + 1] - Y[k])
            if dy > cap:
                f = cap / dy
                Y[k] *= f
                Y[k + 1] *= f
                changed = True
        if not changed:
            break
    return Y


def _render_chain(X: np.ndarray, Y: np.ndarray, beta: np.ndarray):
    """Local (down-valley x, lateral y) channel points through the apexes; seg id per point."""
    xs, ys, sg = [], [], []
    u = np.linspace(0.0, 1.0, 65)
    for k in range(len(X) - 1):
        dx, dy = X[k + 1] - X[k], Y[k + 1] - Y[k]
        omg = _omega_for(abs(dy) / dx, beta[k]) if abs(dy) > 1e-9 else 0.0
        psi = math.copysign(1.0, dy) * omg * np.sin(np.pi * _warp(u, beta[k]))
        cx = np.concatenate([[0.0], np.cumsum(0.5 * (np.cos(psi[1:]) + np.cos(psi[:-1])) * np.diff(u))])
        cy = np.concatenate([[0.0], np.cumsum(0.5 * (np.sin(psi[1:]) + np.sin(psi[:-1])) * np.diff(u))])
        T = dx / cx[-1]
        no = max(1, int(math.ceil(T / STEP)))
        uo = np.linspace(0.0, 1.0, no + 1)
        if k > 0:
            uo = uo[1:]
        lx = np.interp(uo, u, cx) / cx[-1]
        ly = np.interp(uo, u, cy) / cy[-1] if abs(cy[-1]) > 1e-9 else lx
        xs.append(X[k] + lx * dx)
        ys.append(Y[k] + ly * dy)
        sg.append(np.full(len(uo), k))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(sg)


# ---------------------------------------------------------------------------
# Drawing one stem
# ---------------------------------------------------------------------------

def _wall_margin(w):
    return np.maximum(WALL_MARGIN_MIN, WALL_MARGIN_W * np.asarray(w))


def _draw_stem(st: Dict[str, Any], st_pos: int, ctx_in: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One stem, end to end (see the module docstring); None when its route cannot be drawn."""
    seed, nodes, cells_of, sea_ids = ctx_in["seed"], ctx_in["nodes"], ctx_in["cell"], ctx_in["sea_ids"]
    drawn: _Drawn = ctx_in["drawn"]
    water: _Water = ctx_in["water"]
    elevation_fn, map_box = ctx_in["elevation_fn"], ctx_in["map_box"]
    sid = int(st["stem_id"])
    cids = list(st.get("cell_ids") or ())
    is_main = bool(st.get("is_main_stem", False))
    psid = st.get("parent_stem_id")
    psid = int(psid) if psid is not None else None
    flow = dict(st.get("flow_by_cell") or {})
    if len(cids) < 2:
        return None
    land_ids = cids[:-1] if is_main else cids
    cells = [cells_of(c) for c in land_ids]
    if any(c is None for c in cells):
        return None
    par = None
    if not is_main:
        par = drawn.rec.get(psid)
        if par is None or cids[-1] not in par["cids"][:-1]:
            return None
    n_h = len(cids) - 1
    n_land = len(land_ids)
    mouth_sea = cids[-1] if is_main and cids[-1] in sea_ids else None
    borders = [ctx_in["border"](cids[i], cids[i + 1]) for i in range(n_h)]
    if any(b is None for b in borders):
        return None
    rng = _rng(seed, "stem", int(ctx_in["ordinals"].get(cids[0], st_pos)), sid)

    route0 = cells[0].poly.bounds
    ub = np.array([c.poly.bounds for c in cells])
    bounds = (ub[:, 0].min(), ub[:, 1].min(), ub[:, 2].max(), ub[:, 3].max())
    water_geom = water.local((bounds[0] - 8, bounds[1] - 8, bounds[2] + 8, bounds[3] + 8))
    dl = drawn.local(bounds, 40.0)

    # 1. spring, crossings, confluence
    spring = _spring(cells[0], borders[0], elevation_fn, drawn.local(route0, 20.0), water_geom, rng)
    if par is not None:
        j = par["cids"].index(cids[-1])
        k0, k1 = par["hb"][j], par["hb"][j + 1]
        end_hint = par["P"][(k0 + k1) // 2]
    else:
        end_hint = cells[-1].rep
    wgs = [water.local(b.buffer(6.0).bounds, exclude=mouth_sea if (is_main and i == n_h - 1) else None)
           for i, b in enumerate(borders)]
    cross = _crossings(spring, end_hint, borders, cells, map_box, dl, wgs, rng)

    conf = G = None
    sib_conf: Dict[int, np.ndarray] = {}
    if par is not None:
        used = ctx_in["confs"].setdefault(psid, [])
        for osid, orec in drawn.rec.items():
            if orec["parent"] == psid and orec["conf"] is not None:
                sib_conf[osid] = orec["conf"]
        w_trib_end = 0.94 * 0.5 * float(par["W"][k0] + par["W"][k1])
        conf, seg, G = _confluence(par, k0, k1, cells[-1], cross[-1], dl, [u[1] for u in used], w_trib_end, rng)
        kq = _insert_vertex(par, seg, conf)
        conf = par["P"][kq].copy()
        used.append((sid, conf))
        drawn.put(psid, par)
        dl = drawn.local(bounds, 40.0)
    cap_w = float(par["W"][int(np.argmin(np.hypot(*(par["P"] - conf).T)))]) if par is not None else None

    # 2. axis
    raw = [spring]
    prev = spring
    for i in range(n_h):
        tgt = cross[i]
        if is_main and i == n_h - 1:
            b = borders[i]
            s = b.project(shapely.points(tgt))
            p0 = np.array(b.interpolate(max(0.0, s - 0.5)).coords[0])
            p1 = np.array(b.interpolate(min(b.length, s + 0.5)).coords[0])
            t = (p1 - p0) / max(1e-9, float(np.hypot(*(p1 - p0))))
            nrm = np.array([-t[1], t[0]])
            if shapely.contains_xy(cells[i].poly, *(tgt + 0.5 * nrm)):
                nrm = -nrm                                    # nrm points out to sea
            for d in (min(10.0, 0.3 * cells[i].diam), 5.0, 2.5):
                g = tgt - d * nrm
                if cells[i].cover.covers(LineString([g, tgt])):
                    raw += _interior_path(cells[i], prev, g, water_geom)
                    prev = g
                    break
        raw += _interior_path(cells[i], prev, tgt, water_geom)
        prev = tgt
    if par is not None:
        tail = [G, conf] if G is not None else [conf]
        for q in tail:
            raw += _interior_path(cells[-1], prev, q, water_geom)
            prev = q
    R = _resample(np.array(raw), STEP)

    base = _Ctx(_Route(cells, water_geom), water_geom, dl, is_main, conf, psid, sib_conf)

    def widths_on(P: np.ndarray, idx: np.ndarray) -> np.ndarray:
        hb = _hb_from_idx(idx, n_h)
        return _widths(_arc(P), _flow_per_vertex(len(P), hb, cids, flow), cap_w)

    idx_R = base.route.index(R)
    wR = widths_on(R, idx_R)
    m0 = _metrics(R, wR, base, False)
    diam = float(np.median([c.diam for c in cells]))
    sig_pts = float(np.clip(0.2 * diam, 5.0, 18.0)) / STEP

    def axis_bad(m, soft=False):   # soft: the corner-rounding passes may give up 40% of the wall gap
        return _bad(m, np.minimum(_wall_margin(wR), (0.6 if soft else 1.0) * m0["bd"]),
                    np.minimum(WATER_SHORE_CLEAR, m0["wd"]), np.minimum(0.0, m0["dd"]), base, n_land)

    A = _smooth_axis(R, sig_pts, lambda C: _metrics(C, wR, base, False), axis_bad)
    A = _dedupe(A)
    s_ax = _arc(A)
    Lx = float(s_ax[-1])
    idx_A = base.route.index(A)
    w_ax = widths_on(A, idx_A)
    mA = _metrics(A, w_ax, base, False)

    # tangent, left normal, curvature of the axis
    T = np.gradient(A, axis=0)
    T /= np.maximum(1e-9, np.hypot(*T.T))[:, None]
    Nn = np.stack([-T[:, 1], T[:, 0]], 1)
    hd = np.unwrap(np.arctan2(T[:, 1], T[:, 0]))
    kap = _gauss(np.gradient(hd, s_ax) if len(A) > 2 else np.zeros(len(A)), 2.0)

    # 3. slope -> flatness along the axis
    stride = 3
    si = np.unique(np.concatenate([np.arange(0, len(A), stride), [len(A) - 1]]))
    e = np.array([max(0.0, float(elevation_fn(float(A[i, 0]), float(A[i, 1])))) for i in si])
    e = np.interp(s_ax, s_ax[si], e)
    e = _gauss(e, 6.0 / STEP)
    kw = max(1, int(round(20.0 / STEP)))
    lo = np.clip(np.arange(len(A)) - kw, 0, len(A) - 1)
    hi = np.clip(np.arange(len(A)) + kw, 0, len(A) - 1)
    fall_l = np.maximum(0.0, (e[lo] - e[hi]) / np.maximum(4.0, s_ax[hi] - s_ax[lo]))
    ci = np.clip(np.maximum.accumulate(np.where(idx_A >= 0, idx_A, 0)), 0, n_land - 1)
    nxt = [nodes[cids[min(i + 1, len(cids) - 1)]] for i in range(n_land)]
    nxt_e = np.array([_node_elev(nd) for nd in nxt])
    nxt_xy = [np.array([float(_attr(nd, "x")), float(_attr(nd, "y"))]) for nd in nxt]
    fall_c = np.array([max(0.0, cells[i].elev - nxt_e[i]) / max(15.0, float(np.hypot(*(cells[i].xy - nxt_xy[i]))))
                       for i in range(n_land)])
    fall = 0.65 * fall_l + 0.35 * fall_c[ci]
    mtn = np.array([c.ntype == "Mountain" for c in cells])[ci]
    fall = np.where(mtn, np.maximum(fall * 1.45, fall + 0.0022), fall)
    flat = 1.0 - _smoothstep(FALL_FLAT, FALL_STEEP, _gauss(fall, 10.0 / STEP))

    # 4. lateral room on the axis (route wall / coast / drawn rivers / axis curvature)
    room = np.zeros((2, len(A)))
    for k, sgn in enumerate((1.0, -1.0)):
        D = sgn * Nn
        hb_ = _ray_hits(A, D, base.route.E0, base.route.E1)
        marg = np.where(base.route.coast[None, :], WATER_SHORE_CLEAR + 0.5, _wall_margin(w_ax)[:, None])
        r = (hb_ - marg).min(1)
        if dl is not None:
            hd_ = _ray_hits(A, D, dl["A"], dl["B"])
            r = np.minimum(r, (hd_ - _req(w_ax[:, None], dl["w"][None, :])).min(1))
        inner = sgn * kap > 1e-6
        r = np.where(inner, np.minimum(r, 0.75 / np.maximum(1e-6, np.abs(kap))), r)
        room[k] = np.maximum(0.0, r)

    # 5. meander chain, then build/check/shrink
    end_taper = max(0.9 * max(WAVE_MIN, WAVE_WIDTHS * float(w_ax[-1])), 14.0 if par is not None else 10.0)
    X, Y0, beta = _chain(Lx, s_ax, flat, w_ax, end_taper, rng)
    for k in range(1, len(X) - 1):
        h = 0.35 * min(X[k] - X[k - 1], X[k + 1] - X[k])
        win = (s_ax >= X[k] - h) & (s_ax <= X[k] + h)
        rr = room[0 if Y0[k] > 0 else 1][win] if win.any() else np.array([0.0])
        Y0[k] = math.copysign(min(abs(Y0[k]), 0.9 * float(rr.min())), Y0[k])
    mult = np.ones(len(X))
    w_run = np.interp(0.5 * (X[:-1] + X[1:]), s_ax, w_ax)
    thr_b = lambda xv: np.minimum(_wall_margin(np.interp(xv, s_ax, w_ax)), np.interp(xv, s_ax, mA["bd"]))  # noqa: E731
    P = A.copy()
    for rnd in range(SHRINK_ROUNDS + 1):
        Y = _cap_chain(X, Y0 * mult, beta, w_run)
        xl, yl, sg = _render_chain(X, Y, beta)
        xc = np.clip(xl, 0.0, Lx)
        ax = np.stack([np.interp(xc, s_ax, A[:, 0]), np.interp(xc, s_ax, A[:, 1])], 1)
        nv = np.stack([np.interp(xc, s_ax, Nn[:, 0]), np.interp(xc, s_ax, Nn[:, 1])], 1)
        nv /= np.maximum(1e-9, np.hypot(*nv.T))[:, None]
        P = ax + yl[:, None] * nv
        P[0], P[-1] = A[0], A[-1]
        if rnd == SHRINK_ROUNDS:
            break
        idx = base.route.index(P)
        w = widths_on(P, idx)
        m = _metrics(P, w, base, True)
        bad = _bad(m, thr_b(xc), np.minimum(WATER_SHORE_CLEAR, np.interp(xc, s_ax, mA["wd"])),
                   np.minimum(0.0, np.interp(xc, s_ax, mA["dd"])), base, n_land)
        if not bad.any():
            break
        segs = np.unique(sg[bad])
        f = 0.0 if rnd >= SHRINK_ROUNDS - 2 else 0.55
        mult[segs] *= f
        mult[np.minimum(segs + 1, len(X) - 1)] *= f
    return _finish(P, st, cids, n_h, n_land, borders, cells, base, flow, cap_w, conf, is_main, psid, sid)


def _finish(P, st, cids, n_h, n_land, borders, cells, base, flow, cap_w, conf, is_main, psid, sid):
    """Insert an exact vertex on each shared border crossed, slice the hops, set widths."""
    P = _dedupe(P)
    idx = base.route.index(P)
    if is_main:
        idx[-1] = n_land - 1
    idx = np.maximum.accumulate(np.where(idx >= 0, idx, 0))
    idx[0] = 0
    out = [P[0]]
    trans: List[int] = []
    for j in range(1, len(P)):
        a, b = int(idx[j - 1]), int(idx[j])
        for c in range(a, b):                  # normally exactly one border
            seg = LineString([P[j - 1], P[j]])
            hit = seg.intersection(borders[c])
            q = None
            if not hit.is_empty:
                pts = [np.array(g.coords[0]) for g in getattr(hit, "geoms", [hit])]
                q = min(pts, key=lambda p: float(np.hypot(*(p - P[j - 1]))))
            if q is None:                      # bisect on the next cell's interior
                lo_t, hi_t = 0.0, 1.0
                for _ in range(40):
                    mid = 0.5 * (lo_t + hi_t)
                    pm = P[j - 1] + mid * (P[j] - P[j - 1])
                    if shapely.contains_xy(cells[c + 1].poly, pm[0], pm[1]):
                        hi_t = mid
                    else:
                        lo_t = mid
                q = P[j - 1] + hi_t * (P[j] - P[j - 1])
            if float(np.hypot(*(q - out[-1]))) > 1e-6:
                out.append(q)
            trans.append(len(out) - 1)
        if float(np.hypot(*(P[j] - out[-1]))) > 1e-6:
            out.append(P[j])
        elif j == len(P) - 1:
            out[-1] = P[j]
    P = np.array(out)
    hb = [0] + trans[: n_h - 1] + [len(P) - 1]
    while len(hb) < n_h + 1:                   # (only if a border was never crossed)
        hb.insert(-1, hb[-2])
    W = _widths(_arc(P), _flow_per_vertex(len(P), hb, cids, flow), cap_w)
    return dict(sid=sid, P=P, W=W, hb=hb, cids=cids, parent=psid, conf=conf, is_main=is_main)


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------

def draw_river_network(
    dag: Dict[str, Any],
    nodes_by_id: Dict[str, Any],
    node_ordinals: Dict[str, int],
    shared_borders: Dict[Tuple[str, str], Any],
    elevation_fn: Callable[[float, float], float],
    width: float,
    height: float,
    seed: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Draw the rule-2 river network. Returns (river_edges, river_strokes):
    one HAS_RIVER edge per hop {"type", "from", "to", "path": json [[x, y], ...]} and one stroke
    per stem {"stem_id", "is_main_stem", "parent_stem_id", "confluence_xy", "cell_ids",
    "points", "widths"}."""
    stems = dag.get("stems") or []
    sea_ids = set(dag.get("sea_ids") or ())
    if not stems:
        return [], []
    W_, H_ = float(width), float(height)
    map_box = box(1.0 + 1e-4, 1.0 + 1e-4, W_ - 2.0 - 1e-4, H_ - 2.0 - 1e-4)
    cell_cache: Dict[str, Optional[_Cell]] = {}

    def cell(cid: str) -> Optional[_Cell]:
        if cid not in cell_cache:
            node = nodes_by_id.get(cid)
            poly = _node_poly(node) if node is not None else None
            c = None
            if poly is not None and not poly.is_empty:
                clipped = poly.intersection(map_box)
                if clipped.geom_type != "Polygon":
                    parts = [g for g in getattr(clipped, "geoms", ()) if g.geom_type == "Polygon" and not g.is_empty]
                    clipped = max(parts, key=lambda g: g.area) if parts else poly
                c = _Cell(clipped if not clipped.is_empty else poly, node)
            cell_cache[cid] = c
        return cell_cache[cid]

    def border(u: str, v: str) -> Optional[LineString]:
        ln = _as_line(shared_borders.get((u, v)) or shared_borders.get((v, u)))
        if ln is None:
            pu, pv = _node_poly(nodes_by_id.get(u)), _node_poly(nodes_by_id.get(v))
            if pu is not None and pv is not None:
                ln = _as_line(pu.boundary.intersection(pv.boundary))
        return ln

    ctx_in = dict(seed=seed, nodes=nodes_by_id, cell=cell, border=border, sea_ids=sea_ids, drawn=_Drawn(),
                  water=_Water(nodes_by_id), elevation_fn=elevation_fn, map_box=map_box,
                  ordinals=node_ordinals, confs={})
    order: List[int] = []
    for st_pos, st in enumerate(stems):
        rec = _draw_stem(st, st_pos, ctx_in)
        if rec is not None:
            ctx_in["drawn"].put(rec["sid"], rec)
            order.append(rec["sid"])

    river_edges: List[Dict[str, Any]] = []
    river_strokes: List[Dict[str, Any]] = []
    lo, hx, hy = 1.0 + 1e-4, W_ - 2.0 - 1e-4, H_ - 2.0 - 1e-4
    for sid in order:
        r = ctx_in["drawn"].rec[sid]
        pts = [[float(min(hx, max(lo, x))), float(min(hy, max(lo, y)))] for x, y in r["P"]]
        if r["conf"] is not None:
            pts[-1] = [float(r["conf"][0]), float(r["conf"][1])]
        river_strokes.append({
            "stem_id": sid,
            "is_main_stem": r["is_main"],
            "parent_stem_id": r["parent"],
            "confluence_xy": [float(r["conf"][0]), float(r["conf"][1])] if r["conf"] is not None else None,
            "cell_ids": list(r["cids"]),
            "points": pts,
            "widths": [float(w) for w in r["W"]],
        })
        hb = r["hb"]
        for h in range(len(r["cids"]) - 1):
            seg = pts[hb[h]: hb[h + 1] + 1]
            if len(seg) >= 2:
                river_edges.append({"type": "HAS_RIVER", "from": r["cids"][h], "to": r["cids"][h + 1],
                                    "path": json.dumps(seg)})
    return river_edges, river_strokes
