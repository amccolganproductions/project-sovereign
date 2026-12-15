"""Polygon helpers for rooms that are not plain axis-aligned rects.

``geometry.py`` owns the rect laws and the tower shapes; this module owns the
three operations a POLY room needs after it has been cut out of something
bigger, and which the enclosure archetype had to grow privately:

* ``inscribed_box`` — the furnishing rect of a poly room (furnishers place
  beds against ITS walls, so a rect that pokes past the polygon puts a bed in
  the masonry; see ``geometry.round_tower``);
* ``stair_cells`` — the 2.6 m axis-aligned squares a stacked stair can sit in,
  each with the CUT LINE the rest of the room is trimmed back to, so cell and
  chamber share a straight wall a door fits on (subtracting the cell as a
  hole shares nothing: the difference keeps only the exterior ring);
* ``split_tower`` — the two together: a drum becomes a stair cell plus a
  chamber, or nothing when the chamber would fail the width law.

Everything here is pure geometry: no rng, no plan, no catalog.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

EPS = 0.02


def largest(g):
    """The biggest polygon of a possibly-multi geometry (a cut can pinch off
    a sliver at a reflex corner)."""
    if g.is_empty:
        return g
    if g.geom_type == "MultiPolygon":
        return max(g.geoms, key=lambda q: q.area)
    if g.geom_type == "GeometryCollection":
        polys = [q for q in g.geoms if q.geom_type == "Polygon"]
        if not polys:
            return g
        return max(polys, key=lambda q: q.area)
    return g


def half_plane(origin, normal, big: float = 4000.0):
    """The half-plane through ``origin`` on the ``normal`` side, as a big
    polygon fit to intersect with."""
    from shapely.geometry import Polygon
    ox, oy = float(origin[0]), float(origin[1])
    nx, ny = float(normal[0]), float(normal[1])
    n = math.hypot(nx, ny) or 1.0
    nx, ny = nx / n, ny / n
    tx, ty = -ny, nx
    return Polygon([
        (ox + tx * big, oy + ty * big),
        (ox - tx * big, oy - ty * big),
        (ox - tx * big + nx * big, oy - ty * big + ny * big),
        (ox + tx * big + nx * big, oy + ty * big + ny * big),
    ])


def ring_of(shape) -> list[list[float]]:
    """A polygon's CCW exterior ring as plan-frame points, rounded to mm and
    without the repeated closing point — the shape ``_Draft.room`` wants in
    ``poly``."""
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in coords]


def inscribed_box(shape, clear: float = 0.1, step: float = 0.1) -> Optional[list[float]]:
    """The biggest axis-aligned box inside ``shape`` with ``clear`` to spare.
    Grown from the pole of inaccessibility, then pushed out one side at a
    time. None when nothing fits."""
    from shapely.geometry import box as sbox
    if shape.is_empty or shape.area < 1.0:
        return None
    inner = shape.buffer(-clear)
    if inner.is_empty:
        return None
    if inner.geom_type != "Polygon":
        inner = largest(inner)
        if inner.is_empty or inner.geom_type != "Polygon":
            return None
    lo, hi = 0.0, max(inner.bounds[2] - inner.bounds[0], inner.bounds[3] - inner.bounds[1]) / 2.0
    c = inner.representative_point()
    for _ in range(12):
        mid = (lo + hi) / 2.0
        t = inner.buffer(-mid)
        if t.is_empty:
            hi = mid
        else:
            lo = mid
            if t.geom_type != "Polygon":
                t = largest(t)
            c = t.representative_point()
    cx, cy = float(c.x), float(c.y)
    h = 0.0
    for _ in range(80):
        if not inner.contains(sbox(cx - h - step, cy - h - step, cx + h + step, cy + h + step)):
            break
        h += step
    if h <= 0.0:
        return None
    x1, y1, x2, y2 = cx - h, cy - h, cx + h, cy + h
    for _ in range(160):
        grew = False
        for dx1, dy1, dx2, dy2 in ((-step, 0.0, 0.0, 0.0), (0.0, -step, 0.0, 0.0),
                                   (0.0, 0.0, step, 0.0), (0.0, 0.0, 0.0, step)):
            if inner.contains(sbox(x1 + dx1, y1 + dy1, x2 + dx2, y2 + dy2)):
                x1, y1, x2, y2 = x1 + dx1, y1 + dy1, x2 + dx2, y2 + dy2
                grew = True
        if not grew:
            break
    return [round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)]


def stair_cells(shape, side: float = 2.6, step: float = 0.1,
                across: float | None = None) -> list[tuple]:
    """Slide a ``side`` x ``across`` box in from each of the four axis
    extremes of ``shape`` until it sits wholly inside (``across`` defaults to
    ``side``: the newel SQUARE). Returns ``(rect, axis, sign, cut)`` per
    extreme: ``cut`` is the coordinate of the box's INNER edge, the line the
    rest of the room is trimmed back to. The box is axis-aligned because a
    stacked stair carries no yaw. ``side`` runs ACROSS the room -- the depth
    the cut eats -- and ``across`` along the cut wall, so a real straight
    flight is ``side=4.0, across=5.0``."""
    from shapely.geometry import LineString, box as sbox
    across = side if across is None else across
    out = []
    if shape.is_empty:
        return out
    minx, miny, maxx, maxy = shape.bounds
    for axis in (0, 1):
        lo_c, hi_c = (minx, maxx) if axis == 0 else (miny, maxy)
        if hi_c - lo_c < side + 0.2:
            continue
        for sign in (1, -1):
            for k in range(int((hi_c - lo_c - side) / step) + 1):
                far = hi_c - k * step if sign > 0 else lo_c + k * step
                near = far - side if sign > 0 else far + side
                a, b = min(far, near), max(far, near)
                rng_t = []
                for cut in (a, b):
                    ln = (LineString([(cut, miny - 1.0), (cut, maxy + 1.0)]) if axis == 0
                          else LineString([(minx - 1.0, cut), (maxx + 1.0, cut)]))
                    it = shape.intersection(ln)
                    if it.is_empty:
                        rng_t = []
                        break
                    bb = it.bounds
                    rng_t.append((bb[1], bb[3]) if axis == 0 else (bb[0], bb[2]))
                if len(rng_t) != 2:
                    continue
                t_lo, t_hi = max(rng_t[0][0], rng_t[1][0]), min(rng_t[0][1], rng_t[1][1])
                if t_hi - t_lo < across:
                    continue
                mid = (t_lo + t_hi) / 2.0
                rect = ([a, mid - across / 2.0, b, mid + across / 2.0] if axis == 0
                        else [mid - across / 2.0, a, mid + across / 2.0, b])
                if shape.buffer(EPS).contains(sbox(*rect)):
                    out.append(([round(v, 3) for v in rect], axis, sign, round(near, 3)))
                    break
    return out


def split_tower(shape, cell: float = 2.6, min_chamber: float = 3.45,
                prefer=None) -> Optional[dict]:
    """A drum cut into a stair cell and a chamber.

    Returns ``{"stair_rect", "chamber_poly", "chamber_rect"}`` or None when no
    cell leaves a chamber that clears the width law. ``prefer`` is an optional
    plan-frame point (usually the yard side): the cell that ends up FURTHEST
    from it wins, so the chamber keeps the face the yard door needs.
    """
    from shapely.geometry import Polygon
    best = None
    for rect, axis, sign, cut in stair_cells(shape, side=cell):
        nrm = (((1.0, 0.0) if sign > 0 else (-1.0, 0.0)) if axis == 0
               else ((0.0, 1.0) if sign > 0 else (0.0, -1.0)))
        # the chamber is what is left on the far side of the cut line: the
        # cell AND the sliver beyond it leave the room, so the two share a
        # straight `cell`-metre wall
        org = (cut, 0.0) if axis == 0 else (0.0, cut)
        chamber = largest(shape.intersection(half_plane(org, (-nrm[0], -nrm[1]))))
        if chamber.is_empty or chamber.geom_type != "Polygon" or chamber.area < 6.0:
            continue
        c_rect = inscribed_box(chamber)
        if c_rect is None:
            continue
        if min(c_rect[2] - c_rect[0], c_rect[3] - c_rect[1]) < min_chamber:
            continue
        cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
        if prefer is None:
            score = chamber.area
        else:
            score = math.hypot(cx - float(prefer[0]), cy - float(prefer[1]))
        if best is None or score > best[0]:
            best = (score, rect, chamber, c_rect)
    if best is None:
        return None
    _s, rect, chamber, c_rect = best
    return {"stair_rect": [round(v, 3) for v in rect],
            "chamber_poly": ring_of(Polygon(chamber.exterior)),
            "chamber_rect": c_rect}


def straight_span(a, b) -> float:
    """The longest STRAIGHT run two shapely polygons share on their
    boundaries — assemble's door test, on shapes rather than rooms."""
    from shapely.geometry import LineString, MultiLineString
    try:
        inter = a.boundary.buffer(EPS).intersection(b.boundary)
    except Exception:
        return 0.0
    if inter.is_empty:
        return 0.0
    lines = []
    if isinstance(inter, LineString):
        lines = [inter]
    elif isinstance(inter, MultiLineString):
        lines = list(inter.geoms)
    else:
        for g in getattr(inter, "geoms", []):
            if isinstance(g, LineString):
                lines.append(g)
    if not lines:
        return 0.0
    # a run that bends round a corner is not a wall a door fits: measure the
    # longest COLLINEAR piece of each shared line
    best = 0.0
    for ln in lines:
        pts = list(ln.coords)
        run_start = 0
        for i in range(1, len(pts)):
            if i + 1 < len(pts):
                ux, uy = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
                vx, vy = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
                lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
                if lu > 1e-9 and lv > 1e-9 and (ux * vx + uy * vy) / (lu * lv) > 0.9995:
                    continue
            seg = math.hypot(pts[i][0] - pts[run_start][0], pts[i][1] - pts[run_start][1])
            best = max(best, seg)
            run_start = i
    return float(best)


def cap_pieces(region, axis: int, cap: float = 38.0, min_area: float = 6.0):
    """``region`` cut into pieces no longer than ``cap`` along ``axis``
    (0 = x, 1 = y) — assemble's 40 m court nav cap, with slack. Pieces come
    back in order along the axis; anything under ``min_area`` is dropped."""
    from shapely.geometry import box as sbox
    out = []
    if region is None or region.is_empty:
        return out
    parts = ([region] if region.geom_type == "Polygon"
             else [g for g in getattr(region, "geoms", []) if g.geom_type == "Polygon"])
    for p in parts:
        if p.area < min_area:
            continue
        bx1, by1, bx2, by2 = p.bounds
        span = (bx2 - bx1) if axis == 0 else (by2 - by1)
        n = max(1, int(math.ceil((span - 1e-6) / cap)))
        if n == 1:
            out.append(p)
            continue
        step = span / n
        base = bx1 if axis == 0 else by1
        for k in range(n):
            c0, c1 = base + k * step, base + (k + 1) * step
            cut = (sbox(c0, by1 - 1.0, c1, by2 + 1.0) if axis == 0
                   else sbox(bx1 - 1.0, c0, bx2 + 1.0, c1))
            q = p.intersection(cut)
            if q.is_empty:
                continue
            for g in ([q] if q.geom_type == "Polygon" else
                      [z for z in getattr(q, "geoms", []) if z.geom_type == "Polygon"]):
                if g.area >= min_area:
                    out.append(g)
    out.sort(key=lambda g: g.bounds[axis])
    return out
