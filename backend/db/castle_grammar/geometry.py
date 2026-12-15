"""Plan-frame geometry for the castle grammar.

Everything here works on axis-aligned rects ``[x1, y1, x2, y2]`` in the PLAN
frame: origin at the centre of the building's bounding box, +y is NORTH, the
gate always opens on the SOUTH edge (``castle_grounds`` puts the gatehouse
south and ``emit_interior`` rotates the whole frame later). Storeys are
integer ``z``; a rect never carries its own z.

Three laws live here, and every archetype leans on them:

* **Shared-edge doors.** A door exists only where two rooms share a wall span
  (``shared_edge``). ``_Draft.door``'s centroid fallback (castle_plan.py) is
  never reached by the grammar: a door with no span is a bug, and ``_audit``
  says so.
* **Court, outer, shared.** Each side of a room is classified once and
  exclusively: on a court's boundary -> ``court`` (at EVERY z, a court has no
  room above z0); touching a same-z room -> ``shared``; else ``outer``. The
  window mode and the bed wall (``outer``) derive from that, and only from
  that. The old window pass matched the four hull lines at +-w/2, +-l/2, which
  gave every recessed wing zero windows and windowed a court edge twice above
  z0.
* **The frame is centred.** ``validate_plan`` bounds-checks against
  +-width/2 and ``emit_interior`` rotates about (0, 0): an off-centre plan
  fails or sits off-centre in its bailey. ``centre`` is the skeleton's last
  act.
"""
from __future__ import annotations

from typing import Iterable, Optional, Sequence

Rect = Sequence[float]

EPS = 0.02           # wall coincidence tolerance, metres
MIN_DOOR_SPAN = 1.4  # a door wants this much shared wall
SIDES = ("N", "S", "E", "W")


def w_of(r: Rect) -> float:
    return float(r[2]) - float(r[0])


def l_of(r: Rect) -> float:
    return float(r[3]) - float(r[1])


def area(r: Rect) -> float:
    return max(0.0, w_of(r)) * max(0.0, l_of(r))


def centroid(r: Rect) -> tuple[float, float]:
    return (float(r[0]) + float(r[2])) / 2.0, (float(r[1]) + float(r[3])) / 2.0


def overlap_area(a: Rect, b: Rect) -> float:
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox * oy if ox > 0 and oy > 0 else 0.0


def bbox(rects: Iterable[Rect]) -> Optional[list[float]]:
    rs = list(rects)
    if not rs:
        return None
    return [min(r[0] for r in rs), min(r[1] for r in rs),
            max(r[2] for r in rs), max(r[3] for r in rs)]


def side_span(r: Rect, side: str) -> tuple[str, float, float, float]:
    """(axis, coord, lo, hi) of one side: axis 'h' means a horizontal wall at
    y=coord running x in [lo, hi]; 'v' a vertical wall at x=coord over y."""
    x1, y1, x2, y2 = (float(v) for v in r)
    if side == "N":
        return ("h", y2, x1, x2)
    if side == "S":
        return ("h", y1, x1, x2)
    if side == "E":
        return ("v", x2, y1, y2)
    return ("v", x1, y1, y2)


def shared_edge(a: Rect, b: Rect, eps: float = EPS
                ) -> Optional[tuple[str, float, float, float]]:
    """The wall span two rects share, or None.

    Returns ``(axis, coord, lo, hi)`` exactly like ``side_span``: the two
    rects touch along that line over ``[lo, hi]``. A corner touch (zero-length
    span) is None. Tolerance is a wall's thickness of slack, not a metre: a
    room 0.3 m away is NOT adjacent."""
    ax1, ay1, ax2, ay2 = (float(v) for v in a)
    bx1, by1, bx2, by2 = (float(v) for v in b)
    # horizontal wall: a's top meets b's bottom, or the reverse
    for coord, ok in ((ay2, abs(ay2 - by1) < eps), (ay1, abs(ay1 - by2) < eps)):
        if ok:
            lo, hi = max(ax1, bx1), min(ax2, bx2)
            if hi - lo > eps:
                return ("h", coord, lo, hi)
    for coord, ok in ((ax2, abs(ax2 - bx1) < eps), (ax1, abs(ax1 - bx2) < eps)):
        if ok:
            lo, hi = max(ay1, by1), min(ay2, by2)
            if hi - lo > eps:
                return ("v", coord, lo, hi)
    return None


def door_point(a: Rect, b: Rect, min_span: float = MIN_DOOR_SPAN,
               at: float = 0.5) -> Optional[tuple[float, float]]:
    """Where a door between a and b goes: on the shared span, at fraction
    ``at`` along it. None when the span is shorter than a door wants."""
    se = shared_edge(a, b)
    if se is None:
        return None
    axis, coord, lo, hi = se
    if hi - lo < min_span:
        return None
    p1 = (lo, coord) if axis == "h" else (coord, lo)
    p2 = (hi, coord) if axis == "h" else (coord, hi)
    if p1 > p2:
        p1, p2 = p2, p1
    x = p1[0] + (p2[0] - p1[0]) * at
    y = p1[1] + (p2[1] - p1[1]) * at
    return (round(x, 3), round(y, 3))


def _span_on_line(span: tuple[str, float, float, float], line: tuple[str, float, float, float],
                  eps: float = EPS) -> bool:
    """Does the side ``span`` lie on ``line`` with real overlap?"""
    if span[0] != line[0] or abs(span[1] - line[1]) >= eps:
        return False
    return min(span[3], line[3]) - max(span[2], line[2]) > eps


def classify_sides(rect: Rect, same_z: Iterable[Rect], courts: Iterable[Rect],
                   eps: float = EPS) -> dict[str, str]:
    """One verdict per side: 'court' | 'shared' | 'outer'.

    Court wins over shared (a gallery's court wall is a court wall even where a
    stair tower abuts it for a metre), shared wins over outer. A side that
    touches nothing at all is exterior by definition: the building's hull is
    whatever the rooms make it, never a rectangle assumed around them."""
    courts = list(courts)
    same_z = [r for r in same_z if r is not rect]
    out: dict[str, str] = {}
    poly_courts = [court_shape(c) for c in courts if c and isinstance(c[0], (list, tuple))]
    rect_courts = [c for c in courts if not (c and isinstance(c[0], (list, tuple)))]
    for side in SIDES:
        span = side_span(rect, side)
        verdict = "outer"
        for c in rect_courts:
            for cs in SIDES:
                if _span_on_line(span, side_span(c, cs), eps):
                    verdict = "court"
                    break
            if verdict == "court":
                break
        if verdict != "court" and poly_courts:
            from shapely.geometry import LineString
            seg = (LineString([(span[2], span[1]), (span[3], span[1])]) if span[0] == "h"
                   else LineString([(span[1], span[2]), (span[1], span[3])]))
            for pc in poly_courts:
                if pc.boundary.buffer(eps * 2).contains(seg):
                    verdict = "court"
                    break
        if verdict != "court":
            for other in same_z:
                if shared_edge(rect, other, eps) is not None:
                    # shared on THIS side? the shared edge's axis/coord must match
                    se = shared_edge(rect, other, eps)
                    if se and se[0] == span[0] and abs(se[1] - span[1]) < eps:
                        verdict = "shared"
                        break
        out[side] = verdict
    return out


def windows_mode(sides: dict[str, str]) -> str:
    has_outer = any(v == "outer" for v in sides.values())
    has_court = any(v == "court" for v in sides.values())
    if has_outer and has_court:
        return "both"
    if has_outer:
        return "outer"
    if has_court:
        return "court"
    return "none"


def outer_letter(rect: Rect, sides: dict[str, str]) -> str:
    """The bed wall: the longest EXTERIOR side; else the side away from the
    court; else 'N'. Always one of N/S/E/W: bed_positions, cradle_positions and
    chamber_decor (room_catalog.py) KeyError on anything else."""
    def length(side: str) -> float:
        return w_of(rect) if side in ("N", "S") else l_of(rect)
    outer = [s for s in SIDES if sides.get(s) == "outer"]
    if outer:
        return max(outer, key=length)
    court = [s for s in SIDES if sides.get(s) == "court"]
    if court:
        opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}
        away = opposite[max(court, key=length)]
        return away
    return "N"


def has_shape(r: dict) -> bool:
    """A room that is not a plain axis-aligned rect: it carries ``yaw``
    (degrees, about ``pivot`` [x, y]; ``rect`` is then the room's LOCAL frame,
    which furnishing and beds keep using) and/or an explicit convex ``poly``
    (plan-frame points; ``rect`` is then an inscribed rect for furnishing)."""
    return bool(r.get("poly")) or abs(float(r.get("yaw", 0.0) or 0.0)) > 1e-9


def shape_of(r: dict):
    """The room's plan-frame shapely polygon (a box for plain rooms)."""
    from shapely import affinity
    from shapely.geometry import Polygon, box
    if r.get("poly"):
        return Polygon([(float(x), float(y)) for x, y in r["poly"]])
    b = box(*[float(v) for v in r["rect"]])
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) > 1e-9:
        px, py = r.get("pivot") or centroid(r["rect"])
        b = affinity.rotate(b, yaw, origin=(px, py), use_radians=False)
    return b


def local_to_plan(r: dict, x: float, y: float) -> tuple[float, float]:
    """A point in the room's LOCAL (unrotated rect) frame to the plan frame."""
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) < 1e-9:
        return x, y
    import math
    px, py = r.get("pivot") or centroid(r["rect"])
    th = math.radians(yaw)
    dx, dy = x - px, y - py
    return (px + dx * math.cos(th) - dy * math.sin(th), py + dx * math.sin(th) + dy * math.cos(th))


def rotate_vec(r: dict, vx: float, vy: float) -> tuple[float, float]:
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) < 1e-9:
        return vx, vy
    import math
    th = math.radians(yaw)
    return (vx * math.cos(th) - vy * math.sin(th), vx * math.sin(th) + vy * math.cos(th))


def shared_segment_point(a: dict, b: dict, min_span: float = MIN_DOOR_SPAN,
                         at: float = 0.5):
    """Door point between two rooms of ANY shape: the midpoint of the longest
    straight run their boundaries share. None when they share less than a
    door's width. Rect pairs take the fast path in ``door_point``."""
    from shapely.geometry import LineString, MultiLineString
    sa, sb = shape_of(a), shape_of(b)
    inter = sa.buffer(EPS).boundary.intersection(sb.buffer(EPS).boundary) if False else \
        sa.boundary.buffer(EPS).intersection(sb.boundary)
    if inter.is_empty:
        return None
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
        return None
    best = max(lines, key=lambda l: l.length)
    if best.length < min_span:
        return None
    if best.coords[0] > best.coords[-1]:
        best = LineString(list(best.coords)[::-1])
    m = best.interpolate(at, normalized=True)
    return (round(float(m.x), 3), round(float(m.y), 3))


def round_tower(cx: float, cy: float, apothem: float, sides: int = 12,
                flat_to: Optional[str] = None) -> tuple[list[list[float]], list[float]]:
    """A regular polygon tower room and the rect to FURNISH it in.

    Returns ``(poly, rect)``: ``poly`` is the ``sides``-gon of the given
    apothem (wall distance from centre) with one flat face square to the axes
    (so it can sit flush against a range wall: ``flat_to`` "E"/"W"/"N"/"S"
    puts a face on that side, which the default also does); ``rect`` is the
    largest axis-aligned square inside it, shrunk 0.1 m, which is what the
    room's ``rect`` must be: furnishers place things against ITS walls, and
    a rect that pokes past the polygon puts a bed in the masonry."""
    import math
    poly = []
    start = math.pi / sides   # a face normal on each axis
    R = apothem / math.cos(math.pi / sides)
    for i in range(sides):
        a = start + i * 2 * math.pi / sides
        poly.append([round(cx + R * math.cos(a), 3), round(cy + R * math.sin(a), 3)])
    half = apothem / math.sqrt(2.0) - 0.1
    rect = [round(cx - half, 3), round(cy - half, 3), round(cx + half, 3), round(cy + half, 3)]
    return poly, rect


def corner_drum(square: Rect, corner: str, apothem: float, sides: int = 16
                ) -> tuple[list[list[float]], list[float], list[float]]:
    """A corner tower INTEGRATED with its ranges, the way Bodiam's are.

    The drum is centred on the corner cell the two ranges leave (``square``,
    depth x depth) and cut by the two lines the range ends stand on, so:
    the tower room is the circle minus the quadrant that would intrude into
    the ranges and the court; its two flat faces ARE the range-end lines,
    for the whole range depth and beyond; and because the radius is at least
    the square's half-diagonal the corner cell lies wholly inside the drum,
    so there is no notch between tower and range (the user, 2026-09-21: "I
    don't like the gaps in the corners"; and no, real corner towers were not
    separate: the curtain ran straight into them). A circle cut by two
    chords is convex, which the client's floor fan needs.

    ``corner`` is which building corner ("NW", "NE", "SW", "SE"); ``apothem``
    is the wanted wall distance from centre and is raised to the half-diagonal
    when smaller. Returns ``(poly, rect, bbox)``: the polygon, the corner
    square as the furnishing rect (it is inside the drum), and the bbox for
    the massing ``tower`` block (shape "cyl")."""
    import math
    from shapely.geometry import Polygon, box
    x1, y1, x2, y2 = (float(v) for v in square)
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    d = max(x2 - x1, y2 - y1)
    R = max(float(apothem) / math.cos(math.pi / sides), d / math.sqrt(2.0) * 1.03)
    ring = [(cx + R * math.cos(2 * math.pi * i / sides), cy + R * math.sin(2 * math.pi * i / sides))
            for i in range(sides)]
    big = 10.0 * R
    # the quadrant the tower may occupy: away from both ranges
    qx = (x1 - big, x2) if corner in ("NW", "SW") else (x1, x2 + big)
    qy = (y1, y2 + big) if corner in ("NW", "NE") else (y1 - big, y2)
    shape = Polygon(ring).intersection(box(qx[0], qy[0], qx[1], qy[1]))
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    poly = [[round(x, 3), round(y, 3)] for x, y in coords]
    xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
    rect = [round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)]
    return poly, rect, [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]


def court_shape(c):
    """A court entry of ``plan["courts"]`` as a shapely polygon: a rect
    ``[x1, y1, x2, y2]`` or a convex polygon ``[[x, y], ...]``."""
    from shapely.geometry import Polygon, box
    if c and isinstance(c[0], (list, tuple)):
        return Polygon([(float(x), float(y)) for x, y in c])
    return box(*[float(v) for v in c])


def hinge_tower(cx: float, cy: float, apothem: float, sides: int = 8,
                ) -> tuple[list[list[float]], list[float]]:
    """An OCTAGONAL tower at a joint where ranges meet at an angle. Its faces
    lie every 360/sides degrees with the first face square to +x, so a range
    may leave it at 0, 45, 90, 135... degrees (sides=8) with its end wall
    flush against a whole face (Berkeley: the ranges bend at the towers). A
    face is 2 x apothem x tan(pi/sides) wide: for a 7 m range at eight sides,
    apothem 8.5. Returns ``(poly, rect)`` like ``round_tower``."""
    return round_tower(cx, cy, apothem, sides)


def face_span(cx: float, cy: float, apothem: float, sides: int, angle_deg: float
              ) -> tuple[tuple[float, float], tuple[float, float]]:
    """The two endpoints of the tower face whose outward normal points at
    ``angle_deg`` (must be a multiple of 360/sides): where a range at that
    angle should end. The range's end wall is the segment between them."""
    import math
    th = math.radians(angle_deg)
    half = apothem * math.tan(math.pi / sides)
    nx, ny = math.cos(th), math.sin(th)
    tx, ty = -ny, nx
    mx, my = cx + nx * apothem, cy + ny * apothem
    return ((round(mx - tx * half, 3), round(my - ty * half, 3)),
            (round(mx + tx * half, 3), round(my + ty * half, 3)))


def wedge_drum(vertex: tuple[float, float], prev_vertex: tuple[float, float],
               next_vertex: tuple[float, float], depth: float = 7.0, cell: float | None = None,
               sides: int = 16, apothem: float | None = None,
               depth_prev: float | None = None, depth_next: float | None = None
               ) -> tuple[list[list[float]], list[float], list[float]]:
    """The corner drum for a court of ANY convex shape, sized like a real one.

    Convention (matches ``court_polygon``/``clip_court``): the court is CCW,
    each range lies OUTSIDE its edge (to the right), ``depth`` deep, and its
    rooms start ``cell`` past the vertex (default depth/2) and end ``cell``
    before the next; the CORNER CELL is the mitred region between the two
    range-end lines, the two outer faces and the court chord. The drum is a
    circle centred on that cell's centroid, just big enough to contain the
    cell, cut by the two range-end lines and the court chord: it fills the
    corner without a notch, its flat faces are the range ends for their whole
    depth, it bulges outward, and it is about 1.5 x the range depth across
    (Bodiam). Convex. ``clip_court(court, cell)`` chamfers the court with the
    same chord. When ``depth_prev`` and ``depth_next`` differ, the drum's
    radius is the larger flank's cell radius, the two range-end cut lines
    each use their own flank's depth, the court chord stays straight, and the
    result stays convex with no notch. Returns ``(poly, rect, bbox)``; ``rect``
    is the furnishing square. ``apothem`` is accepted for old callers and
    ignored."""
    import math
    from shapely import affinity
    from shapely.geometry import Point, Polygon, box
    dp = float(depth_prev) if depth_prev is not None else float(depth)
    dn = float(depth_next) if depth_next is not None else float(depth)
    if cell is None:
        cell = max(dp, dn) * 0.4
    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(bx, by):
        dx, dy = bx - vx, by - vy
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n
    up = unit(float(prev_vertex[0]), float(prev_vertex[1]))
    un = unit(float(next_vertex[0]), float(next_vertex[1]))
    # outward normals: right of the CCW edge vertex->next is (uy, -ux); the
    # edge prev->vertex runs along -up so its right normal is (-upy, upx)
    on = (un[1], -un[0])
    op = (-up[1], up[0])
    # inner ends of the range-end walls, and their outer ends
    ia = (vx + un[0] * cell, vy + un[1] * cell)
    ib = (vx + up[0] * cell, vy + up[1] * cell)
    oa = (ia[0] + on[0] * dn, ia[1] + on[1] * dn)
    ob = (ib[0] + op[0] * dp, ib[1] + op[1] * dp)
    # the outer corner: where the two outer faces (offset lines) meet
    # line A: through oa along un; line B: through ob along up
    det = un[0] * (-up[1]) - un[1] * (-up[0])
    if abs(det) < 1e-9:
        O = ((oa[0] + ob[0]) / 2, (oa[1] + ob[1]) / 2)
    else:
        rx, ry = ob[0] - oa[0], ob[1] - oa[1]
        t = (rx * (-up[1]) - ry * (-up[0])) / det
        O = (oa[0] + un[0] * t, oa[1] + un[1] * t)
    cell_poly = Polygon([ia, oa, O, ob, ib])
    if not cell_poly.is_valid or cell_poly.area < 1e-6:
        cell_poly = Polygon([ia, oa, ob, ib]).convex_hull
    c = cell_poly.centroid
    cx, cy = float(c.x), float(c.y)
    R = max(math.hypot(px - cx, py - cy) for px, py in cell_poly.exterior.coords) * 1.02
    if dp != dn:
        d_max = max(dp, dn)
        c_max = d_max * 0.4
        iam = (vx + un[0] * c_max, vy + un[1] * c_max)
        ibm = (vx + up[0] * c_max, vy + up[1] * c_max)
        oam = (iam[0] + on[0] * d_max, iam[1] + on[1] * d_max)
        obm = (ibm[0] + op[0] * d_max, ibm[1] + op[1] * d_max)
        if abs(det) < 1e-9:
            Om = ((oam[0] + obm[0]) / 2, (oam[1] + obm[1]) / 2)
        else:
            rx_m, ry_m = obm[0] - oam[0], obm[1] - oam[1]
            t_m = (rx_m * (-up[1]) - ry_m * (-up[0])) / det
            Om = (oam[0] + un[0] * t_m, oam[1] + un[1] * t_m)
        cp_m = Polygon([iam, oam, Om, obm, ibm])
        if not cp_m.is_valid or cp_m.area < 1e-6:
            cp_m = Polygon([iam, oam, obm, ibm]).convex_hull
        R_larger = max(math.hypot(px - cp_m.centroid.x, py - cp_m.centroid.y) for px, py in cp_m.exterior.coords) * 1.02
        R = max(R, R_larger)
    ring = [(cx + R * math.cos(2 * math.pi * k / sides), cy + R * math.sin(2 * math.pi * k / sides))
            for k in range(sides)]
    shape = Polygon(ring)
    big = 10.0 * R + 100.0

    def keep_side_of(p0, direction_deg, inside_pt):
        hp = affinity.translate(affinity.rotate(box(-big, 0.0, big, big), direction_deg, origin=(0, 0)),
                                xoff=p0[0], yoff=p0[1])
        if not hp.contains(Point(*inside_pt)):
            hp = affinity.translate(affinity.rotate(box(-big, -big, big, 0.0), direction_deg, origin=(0, 0)),
                                    xoff=p0[0], yoff=p0[1])
        return hp
    # the two range-end lines (through ia along on; through ib along op), keep the cell's side
    shape = shape.intersection(keep_side_of(ia, math.degrees(math.atan2(on[1], on[0])), (cx, cy)))
    shape = shape.intersection(keep_side_of(ib, math.degrees(math.atan2(op[1], op[0])), (cx, cy)))
    # the court chord (ia-ib), keep the cell's side
    shape = shape.intersection(keep_side_of(ia, math.degrees(math.atan2(ib[1] - ia[1], ib[0] - ia[0])), (cx, cy)))
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    poly = [[round(x, 3), round(y, 3)] for x, y in coords]
    best = [cx - 1.0, cy - 1.0, cx + 1.0, cy + 1.0]
    for half in [x * 0.25 for x in range(4, 60)]:
        cand = box(cx - half, cy - half, cx + half, cy + half)
        if shape.buffer(0.02).contains(cand):
            best = [round(cx - half, 3), round(cy - half, 3), round(cx + half, 3), round(cy + half, 3)]
        else:
            break
    xs = [q[0] for q in poly]; ys = [q[1] for q in poly]
    return poly, best, [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]


def corner_square(vertex: tuple[float, float], prev_vertex: tuple[float, float],
                  next_vertex: tuple[float, float], depth: float,
                  cell: float | None = None
                  ) -> tuple[list[list[float]], list[float], float, list[float]]:
    """A SQUARE tower of side 1.5 * depth whose centre sits on the vertex's
    interior bisector at the same distance as wedge_drum's centre, rotated so
    one side is parallel to the PREVIOUS edge; it covers both range end cells
    and presents one straight face to the court.

    Returns ``(poly, rect, yaw, pivot)``: ``poly`` is the 4-point square in
    plan coordinates; ``rect``, ``yaw`` and ``pivot`` allow stacked stair
    rooms to use ``Strip.room_fields``-style rotated rects.

    Example:
        >>> v = (22.0, 0.0)
        >>> vp = (6.798, -20.923)
        >>> vn = (6.798, 20.923)
        >>> poly, rect, yaw, pivot = corner_square(v, vp, vn, depth=7.4, cell=2.0)
        >>> from shapely.geometry import Polygon, LineString
        >>> sq = Polygon(poly)
        >>> # Both range ends fall inside it:
        >>> assert sq.buffer(0.02).covers(LineString([(20.26, 2.395), (26.247, 6.744)]))
        >>> assert sq.buffer(0.02).covers(LineString([(20.26, -2.395), (26.247, -6.744)]))
    """
    import math
    from shapely import affinity
    from shapely.geometry import Polygon, box
    if cell is None:
        cell = depth * 0.25
    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(bx, by):
        dx, dy = bx - vx, by - vy
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n
    up = unit(float(prev_vertex[0]), float(prev_vertex[1]))
    un = unit(float(next_vertex[0]), float(next_vertex[1]))
    on = (un[1], -un[0])
    op = (-up[1], up[0])
    ia = (vx + un[0] * cell, vy + un[1] * cell)
    ib = (vx + up[0] * cell, vy + up[1] * cell)
    oa = (ia[0] + on[0] * depth, ia[1] + on[1] * depth)
    ob = (ib[0] + op[0] * depth, ib[1] + op[1] * depth)
    det = un[0] * (-up[1]) - un[1] * (-up[0])
    if abs(det) < 1e-9:
        O = ((oa[0] + ob[0]) / 2, (oa[1] + ob[1]) / 2)
    else:
        rx, ry = ob[0] - oa[0], ob[1] - oa[1]
        t = (rx * (-up[1]) - ry * (-up[0])) / det
        O = (oa[0] + un[0] * t, oa[1] + un[1] * t)
    cell_poly = Polygon([ia, oa, O, ob, ib])
    if not cell_poly.is_valid or cell_poly.area < 1e-6:
        cell_poly = Polygon([ia, oa, ob, ib]).convex_hull
    c = cell_poly.centroid
    cx, cy = float(c.x), float(c.y)

    side = 1.5 * depth
    half = side / 2.0
    dx = vx - float(prev_vertex[0])
    dy = vy - float(prev_vertex[1])
    yaw = math.degrees(math.atan2(dy, dx))

    rect = [round(cx - half, 3), round(cy - half, 3), round(cx + half, 3), round(cy + half, 3)]
    pivot = [round(cx, 3), round(cy, 3)]

    sq_box = box(cx - half, cy - half, cx + half, cy + half)
    sq_rot = affinity.rotate(sq_box, yaw, origin=(cx, cy), use_radians=False)
    coords = list(sq_rot.exterior.coords)[:-1]
    if not sq_rot.exterior.is_ccw:
        coords = coords[::-1]
    poly = [[round(x, 3), round(y, 3)] for x, y in coords]
    return poly, rect, round(yaw, 4), pivot


def corner_octagon(vertex: tuple[float, float], prev_vertex: tuple[float, float],
                   next_vertex: tuple[float, float], depth: float,
                   cell: float | None = None
                   ) -> tuple[list[list[float]], list[float], float, list[float]]:
    """An OCTAGONAL corner tower: ``corner_square``'s contract with eight
    sides instead of four.

    Same centre (the corner cell's centroid) and the same orientation — one
    FACE square to the PREVIOUS edge, so a range leaves it on a flat — but
    the apothem is grown until the whole corner cell is inside, which is what
    keeps both range ends covered. Convex, so the caller may cut it flush
    against the two range-end lines and the court chord exactly as it cuts a
    square (``arch_enclosure``'s ``_flush_cut``).

    Returns ``(poly, rect, yaw, pivot)`` like ``corner_square``; ``poly`` is
    the eight plan-frame points, and callers that cut it flush recompute
    their own furnishing rect from the cut shape.

    Example:
        >>> v = (22.0, 0.0)
        >>> vp = (6.798, -20.923)
        >>> vn = (6.798, 20.923)
        >>> poly, rect, yaw, pivot = corner_octagon(v, vp, vn, depth=7.4, cell=2.0)
        >>> from shapely.geometry import Polygon, LineString
        >>> oc = Polygon(poly)
        >>> assert len(poly) == 8 and oc.equals(oc.convex_hull)
        >>> # both range-end walls are inside it, so each range docks on a flat
        >>> assert oc.buffer(0.02).covers(LineString([(20.824, 1.618), (26.811, 5.967)]))
        >>> assert oc.buffer(0.02).covers(LineString([(20.824, -1.618), (26.811, -5.967)]))
    """
    import math
    from shapely.geometry import Polygon
    if cell is None:
        cell = depth * 0.25
    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(bx, by):
        dx, dy = bx - vx, by - vy
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n
    up = unit(float(prev_vertex[0]), float(prev_vertex[1]))
    un = unit(float(next_vertex[0]), float(next_vertex[1]))
    on = (un[1], -un[0])
    op = (-up[1], up[0])
    ia = (vx + un[0] * cell, vy + un[1] * cell)
    ib = (vx + up[0] * cell, vy + up[1] * cell)
    oa = (ia[0] + on[0] * depth, ia[1] + on[1] * depth)
    ob = (ib[0] + op[0] * depth, ib[1] + op[1] * depth)
    det = un[0] * (-up[1]) - un[1] * (-up[0])
    if abs(det) < 1e-9:
        O = ((oa[0] + ob[0]) / 2, (oa[1] + ob[1]) / 2)
    else:
        rx, ry = ob[0] - oa[0], ob[1] - oa[1]
        t = (rx * (-up[1]) - ry * (-up[0])) / det
        O = (oa[0] + un[0] * t, oa[1] + un[1] * t)
    cell_poly = Polygon([ia, oa, O, ob, ib])
    if not cell_poly.is_valid or cell_poly.area < 1e-6:
        cell_poly = Polygon([ia, oa, ob, ib]).convex_hull
    c = cell_poly.centroid
    cx, cy = float(c.x), float(c.y)

    # the apothem must reach every corner of the cell, so the tower covers
    # both range ends; the circumradius follows from the apothem for 8 sides
    apothem = max(math.hypot(px - cx, py - cy) for px, py in cell_poly.exterior.coords) * 1.02
    Rc = apothem / math.cos(math.pi / 8.0)
    yaw = math.degrees(math.atan2(vy - float(prev_vertex[1]), vx - float(prev_vertex[0])))
    th0 = math.radians(yaw) - math.pi / 8.0     # a FACE normal lands on yaw
    pts = [(cx + Rc * math.cos(th0 + 2 * math.pi * k / 8.0),
            cy + Rc * math.sin(th0 + 2 * math.pi * k / 8.0)) for k in range(8)]
    oc = Polygon(pts)
    if not oc.exterior.is_ccw:
        pts = pts[::-1]
    poly = [[round(x, 3), round(y, 3)] for x, y in pts]
    rect = [round(cx - apothem, 3), round(cy - apothem, 3),
            round(cx + apothem, 3), round(cy + apothem, 3)]
    return poly, rect, round(yaw, 4), [round(cx, 3), round(cy, 3)]


class KeepDrumResult(tuple):
    """Result of ``keep_drum``: ``(poly, (station_prev, station_next))``."""

    @property
    def poly(self) -> list[list[float]]:
        return self[0]

    @property
    def stations(self) -> tuple[float, float]:
        return self[1]

    @property
    def station_prev(self) -> float:
        return self[1][0]

    @property
    def station_next(self) -> float:
        return self[1][1]


def keep_drum(vertex: tuple[float, float], prev_vertex: tuple[float, float],
              next_vertex: tuple[float, float], depth: float,
              cell: float | None = None, scale: float = 2.0,
              sides: int = 16
              ) -> KeepDrumResult:
    """Berkeley's great round tower that INTRUDES into the court.

    Radius R = scale * (the radius wedge_drum would use); centre = vertex
    moved 0.2 * R along the interior bisector (INTO the court). The polygon
    is the circle (16-gon) minus the two flanking ranges' ground (the region
    beyond each range's station on the OUTER side of its edge), so the ranges
    abut it on straight end faces a full range depth long while the circle
    stays whole inside the court (the bite) and on its outer arc. CONCAVE at
    the two dock points; the client ear-clips.

    Returns ``(poly, (station_prev, station_next))`` where stations are how
    far from the vertex each range must start so the archetype can shorten
    them."""
    import math
    from shapely import affinity
    from shapely.geometry import Point, Polygon, box
    if cell is None:
        cell = depth * 0.4
    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(bx, by):
        dx, dy = bx - vx, by - vy
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n
    up = unit(float(prev_vertex[0]), float(prev_vertex[1]))
    un = unit(float(next_vertex[0]), float(next_vertex[1]))
    on = (un[1], -un[0])
    op = (-up[1], up[0])
    ia = (vx + un[0] * cell, vy + un[1] * cell)
    ib = (vx + up[0] * cell, vy + up[1] * cell)
    oa = (ia[0] + on[0] * depth, ia[1] + on[1] * depth)
    ob = (ib[0] + op[0] * depth, ib[1] + op[1] * depth)
    det = un[0] * (-up[1]) - un[1] * (-up[0])
    if abs(det) < 1e-9:
        O = ((oa[0] + ob[0]) / 2, (oa[1] + ob[1]) / 2)
    else:
        rx, ry = ob[0] - oa[0], ob[1] - oa[1]
        t = (rx * (-up[1]) - ry * (-up[0])) / det
        O = (oa[0] + un[0] * t, oa[1] + un[1] * t)
    cell_poly = Polygon([ia, oa, O, ob, ib])
    if not cell_poly.is_valid or cell_poly.area < 1e-6:
        cell_poly = Polygon([ia, oa, ob, ib]).convex_hull
    c = cell_poly.centroid
    R_wedge = max(math.hypot(px - c.x, py - c.y) for px, py in cell_poly.exterior.coords) * 1.02

    R = scale * R_wedge
    bis = (up[0] + un[0], up[1] + un[1])
    bn = math.hypot(bis[0], bis[1]) or 1.0
    bis_in = (bis[0] / bn, bis[1] / bn)

    # The great tower stands ON the corner, a fifth of its radius inside the
    # ring, so half of it bulges into the court (Berkeley's shell keep) and
    # half stands proud outside. It is cut flat ONLY where each flanking range
    # docks: the range starts at the station u_s where the circle is exactly
    # one range depth deep outside the court line, so the range's whole end
    # face (u_s, v in [0, depth]) is shared straight wall and a door fits; the
    # circle is intact inside the court (the bite) and on the outer arc. The
    # first version cut the circle to a fan whose apex pointed into the court
    # and read as a wedge, not a tower.
    cx = vx + bis_in[0] * 0.2 * R
    cy = vy + bis_in[1] * 0.2 * R

    ring = [(cx + R * math.cos(2 * math.pi * k / sides), cy + R * math.sin(2 * math.pi * k / sides))
            for k in range(sides)]
    shape = Polygon(ring)
    big = 10.0 * R + 100.0

    def dock(u_dir, out_dir):
        """Station along the edge (from the vertex) where the circle is
        `depth` deep on the outer side, and the box {u > u_s, v > 0} to cut."""
        c_u = (cx - vx) * u_dir[0] + (cy - vy) * u_dir[1]
        c_v = (cx - vx) * out_dir[0] + (cy - vy) * out_dir[1]     # negative: centre inside
        under = R * R - (depth - c_v) ** 2
        if under <= 0.0:
            u_s = c_u + R * 0.9
        else:
            u_s = c_u + math.sqrt(under)
        u_s = max(u_s, cell)
        ang = math.degrees(math.atan2(u_dir[1], u_dir[0]))
        # box in the edge frame: u from u_s to big, on the OUTER side of the
        # edge. Which side is outer depends on which way u_dir runs along the
        # ring (toward the next vertex it is the right; toward the previous
        # vertex the left), so test the box against the outward normal.
        cutter = affinity.translate(affinity.rotate(box(u_s, -big, big, 0.0), ang, origin=(0, 0)),
                                    xoff=vx, yoff=vy)
        cc = cutter.centroid
        if (cc.x - vx) * out_dir[0] + (cc.y - vy) * out_dir[1] < 0:
            cutter = affinity.translate(affinity.rotate(box(u_s, 0.0, big, big), ang, origin=(0, 0)),
                                        xoff=vx, yoff=vy)
        return u_s, cutter

    station_next, cut_next = dock(un, on)
    station_prev, cut_prev = dock(up, op)
    shape = shape.difference(cut_next).difference(cut_prev)
    # the two cuts can leave a hair-thin sliver or a self-touching corner
    # where they meet the circle; GEOS then throws "side location conflict"
    # in every later intersection. Heal and drop micro-edges.
    shape = shape.buffer(0)
    if shape.geom_type != "Polygon":
        shape = max(shape.geoms, key=lambda g: g.area)
    shape = shape.simplify(0.02, preserve_topology=True)
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    poly = [[round(x, 3), round(y, 3)] for x, y in coords]
    return KeepDrumResult((poly, (round(station_prev, 3), round(station_next, 3))))


def clip_court(court: list, cell: float = 0.0, cells: Sequence[float] | None = None,
               convex: bool = True) -> list[list[float]]:
    """Chamfer every corner of a CCW court by the chord its corner drum
    stands on (see ``wedge_drum``): the triangle vertex / vertex+depth along
    each edge is cut off. Returns the new CCW polygon.
    ``cells`` is a per-vertex list of cell sizes; default is ``cell`` for all.
    When ``convex=False``, preserves vertex order without taking convex hull."""
    import math
    from shapely.geometry import Polygon
    n = len(court)
    pts = []
    for i in range(n):
        c_i = cells[i] if cells is not None else cell
        vx, vy = float(court[i][0]), float(court[i][1])
        px, py = float(court[(i - 1) % n][0]), float(court[(i - 1) % n][1])
        nx_, ny_ = float(court[(i + 1) % n][0]), float(court[(i + 1) % n][1])
        for tx, ty in ((px, py), (nx_, ny_)):
            dx, dy = tx - vx, ty - vy
            L = math.hypot(dx, dy) or 1.0
            pts.append((vx + dx / L * min(c_i, L / 2.0), vy + dy / L * min(c_i, L / 2.0)))
    if convex:
        hull = Polygon(pts).convex_hull
        coords = list(hull.exterior.coords)[:-1]
        if not hull.exterior.is_ccw:
            coords = coords[::-1]
    else:
        coords = list(pts)
        if len(coords) >= 3:
            p = Polygon(coords)
            if not p.exterior.is_ccw:
                coords = coords[::-1]
    return [[round(x, 3), round(y, 3)] for x, y in coords]


def court_polygon(rng=None, n: int = 5, radius: float = 20.0, jitter: float = 0.18,
                  flat_south: bool = True, convex: bool = True,
                  vertices: Sequence | None = None) -> list[list[float]]:
    """A convex court of ``n`` sides with rolled irregularity: vertices on a
    circle of ``radius`` with their angles and radii jittered, then the
    convex hull, rotated so the LOWEST edge is horizontal (the gate range
    stands on it, and the gate opens south). Returns CCW plan-frame points.
    When ``convex=False``, preserves vertex order without taking convex hull."""
    import math
    from shapely.geometry import MultiPoint, Polygon
    if vertices is not None:
        pts = [(float(p[0]), float(p[1])) for p in vertices]
    elif isinstance(rng, (list, tuple)) and len(rng) > 0 and isinstance(rng[0], (list, tuple)):
        pts = [(float(p[0]), float(p[1])) for p in rng]
    elif isinstance(n, (list, tuple)):
        pts = [(float(p[0]), float(p[1])) for p in n]
    else:
        pts = []
        for i in range(n):
            a = 2 * math.pi * i / n + rng.uniform(-jitter, jitter) * (2 * math.pi / n)
            r = radius * (1.0 + rng.uniform(-jitter, jitter))
            pts.append((r * math.cos(a), r * math.sin(a)))
    if convex:
        hull = MultiPoint(pts).convex_hull
        coords = list(hull.exterior.coords)[:-1]
        if not hull.exterior.is_ccw:
            coords = coords[::-1]
    else:
        coords = list(pts)
        if len(coords) >= 3:
            poly = Polygon(coords)
            if not poly.exterior.is_ccw:
                coords = coords[::-1]
    if flat_south:
        # find the edge whose midpoint is lowest and rotate it flat
        best = None
        for i in range(len(coords)):
            (x0, y0), (x1, y1) = coords[i], coords[(i + 1) % len(coords)]
            my = (y0 + y1) / 2
            if best is None or my < best[0]:
                best = (my, math.atan2(y1 - y0, x1 - x0))
        ang = -best[1]
        ca, sa = math.cos(ang), math.sin(ang)
        coords = [(x * ca - y * sa, x * sa + y * ca) for x, y in coords]
    return [[round(x, 3), round(y, 3)] for x, y in coords]


def subtract_poly(court_pts: Sequence, poly_pts: Sequence) -> list[list[float]]:
    """Carve a polygonal intrusion (e.g. a keep drum) out of the court.

    Returns the shapely ``difference`` of the court by the poly as a single
    ring of [x, y] coordinates in CCW order without a repeated closing point.
    Raises ValueError if the difference is not a single polygon."""
    import math
    from shapely.geometry import Polygon
    if isinstance(poly_pts, tuple) and len(poly_pts) >= 1 and isinstance(poly_pts[0], list):
        poly_pts = poly_pts[0]
    c_poly = court_pts if isinstance(court_pts, Polygon) else Polygon(court_pts)
    p_poly = poly_pts if isinstance(poly_pts, Polygon) else Polygon(poly_pts)
    diff = c_poly.difference(p_poly)
    # A dock point can land exactly on the chamfered court edge and pinch off
    # a sliver at a single vertex (a "self-intersection" ring that GEOS then
    # refuses in every later intersection). Heal: split at the pinch, keep
    # the court, drop the sliver, and shave micro-edges.
    diff = diff.buffer(0)
    if diff.geom_type == "MultiPolygon":
        diff = max(diff.geoms, key=lambda g: g.area)
    diff = diff.simplify(0.02, preserve_topology=True)
    if diff.geom_type != "Polygon" or bool(diff.interiors):
        raise ValueError(f"subtract_poly difference is not a single polygon: {diff.geom_type}")
    # a SPIKE (the ring runs out to a vertex and straight back along the same
    # line) survives both buffer(0) and simplify; it is the chamfer point of
    # the keep's vertex lying beyond the dock on the same court line. Drop
    # any vertex whose two edges are antiparallel, and any near-duplicate.
    pts = [list(q) for q in diff.exterior.coords[:-1]]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            ax, ay = pts[i - 1]
            bx, by = pts[i]
            cx, cy = pts[(i + 1) % len(pts)]
            ux, uy = bx - ax, by - ay
            vx_, vy_ = cx - bx, cy - by
            lu = math.hypot(ux, uy)
            lv = math.hypot(vx_, vy_)
            if lu < 0.02 or lv < 0.02:
                del pts[i]
                changed = True
                break
            cosang = (ux * vx_ + uy * vy_) / (lu * lv)
            if cosang < -0.999:          # out and straight back
                del pts[i]
                changed = True
                break
    diff = Polygon(pts)
    if not diff.is_valid:
        diff = diff.buffer(0)
        if diff.geom_type == "MultiPolygon":
            diff = max(diff.geoms, key=lambda g: g.area)
    coords = list(diff.exterior.coords)[:-1]
    if not diff.exterior.is_ccw:
        coords = coords[::-1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in coords]


def wing_yaw(pivot: tuple[float, float], rect: Rect, yaw_deg: float) -> dict:
    """The fields a rotated-wing room carries: ``{"yaw", "pivot"}``. Every
    room of one wing shares the SAME pivot and yaw, so doors between them are
    the plain rect doors rotated together; the wing meets an axis-aligned
    block through a JUNCTION room carrying an explicit ``poly`` (a trapezoid
    whose one edge is flush with the block and whose other is flush with the
    wing's rotated end)."""
    return {"yaw": float(yaw_deg), "pivot": [float(pivot[0]), float(pivot[1])]}


def mirror_x_rect(r: Rect) -> list[float]:
    return [-float(r[2]), float(r[1]), -float(r[0]), float(r[3])]


def mirror_x_plan(plan: dict) -> None:
    """Mirror the whole plan east-west in place (the gate stays south). Every
    rect, door point, entrance and massing block flips; ``outer`` letters E/W
    swap so the bed wall still names the exterior."""
    swap = {"E": "W", "W": "E"}
    for r in plan["rooms"]:
        r["rect"] = mirror_x_rect(r["rect"])
        r["outer"] = swap.get(r.get("outer", "N"), r.get("outer", "N"))
        if r.get("pivot"):
            r["pivot"] = [-float(r["pivot"][0]), float(r["pivot"][1])]
        if r.get("yaw"):
            r["yaw"] = -float(r["yaw"])
        if r.get("poly"):
            r["poly"] = [[-float(x), float(y)] for x, y in r["poly"]]
    for d in plan["doors"]:
        d["x"] = round(-d["x"], 3)
    e = plan.get("entrance")
    if e:
        e["x"] = round(-e["x"], 3)
    for c in plan.get("courts", []):
        if c and isinstance(c[0], (list, tuple)):
            c[:] = [[-float(x), float(y)] for x, y in c][::-1]
        else:
            c[:] = mirror_x_rect(c)
    if plan.get("court"):
        plan["court"] = mirror_x_rect(plan["court"])
    for m in plan.get("massing", []):
        x1, x2 = -m["x2"], -m["x1"]
        m["x1"], m["x2"] = x1, x2


def centre_plan(plan: dict) -> tuple[float, float]:
    """Shift every rect so the bbox of the ROOMS is centred on the origin;
    returns (width, length). Massing may overhang (a forebuilding, an apse)
    and is shifted with the rooms, never counted in the bbox."""
    bb = bbox(list(shape_of(r).bounds) if has_shape(r) else r["rect"] for r in plan["rooms"])
    if bb is None:
        return 0.0, 0.0
    cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
    if abs(cx) > 1e-9 or abs(cy) > 1e-9:
        def sh(r: Rect) -> list[float]:
            return [round(r[0] - cx, 3), round(r[1] - cy, 3),
                    round(r[2] - cx, 3), round(r[3] - cy, 3)]
        for r in plan["rooms"]:
            r["rect"] = sh(r["rect"])
            if r.get("pivot"):
                r["pivot"] = [round(float(r["pivot"][0]) - cx, 3), round(float(r["pivot"][1]) - cy, 3)]
            if r.get("poly"):
                r["poly"] = [[round(float(x) - cx, 3), round(float(y) - cy, 3)] for x, y in r["poly"]]
        for d in plan["doors"]:
            d["x"] = round(d["x"] - cx, 3)
            d["y"] = round(d["y"] - cy, 3)
        e = plan.get("entrance")
        if e:
            e["x"] = round(e["x"] - cx, 3)
            e["y"] = round(e["y"] - cy, 3)
        for c in plan.get("courts", []):
            if c and isinstance(c[0], (list, tuple)):
                c[:] = [[round(float(x) - cx, 3), round(float(y) - cy, 3)] for x, y in c]
            else:
                c[:] = sh(c)
        if plan.get("court"):
            plan["court"] = sh(plan["court"])
        for m in plan.get("massing", []):
            m["x1"], m["x2"] = round(m["x1"] - cx, 3), round(m["x2"] - cx, 3)
            m["y1"], m["y2"] = round(m["y1"] - cy, 3), round(m["y2"] - cy, 3)
    return round(bb[2] - bb[0], 3), round(bb[3] - bb[1], 3)


def apply_edges(plan: dict) -> None:
    """Stamp ``windows`` and ``outer`` on every room from geometry alone
    (the classification law above). Courts come from ``plan['courts']`` (all
    of them) or the legacy single ``plan['court']``."""
    courts = list(plan.get("courts") or ([plan["court"]] if plan.get("court") else []))
    by_z: dict[int, list] = {}
    for r in plan["rooms"]:
        by_z.setdefault(int(r["z"]), []).append(r)
    for z, rooms in by_z.items():
        rects = [r["rect"] for r in rooms]
        for r in rooms:
            if has_shape(r):
                # a rotated or polygonal room keeps the archetype's windows
                # mode and its bed wall: emit walks its edges geometrically
                r.setdefault("outer", "N")
                r["sides"] = {}
                continue
            sides = classify_sides(r["rect"], [x for x in rects if x is not r["rect"]], courts)
            r["sides"] = sides
            if r["kind"] in ("courtyard", "kitchen_court", "inner_court", "pleasance"):
                r["windows"] = "none"
            elif int(r["z"]) < 0:
                r["windows"] = "none"
            else:
                r["windows"] = windows_mode(sides)
            r["outer"] = outer_letter(r["rect"], sides)
