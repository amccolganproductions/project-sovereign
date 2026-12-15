"""
sketch.py — the castle-layout epic's REVIEW GATE.

A PIL renderer of castle plan dicts to PNG contact sheets. No database, no
client, no world boot: it calls the solver in memory (or reads a world's
cached plan JSON), draws every storey of every plan at one shared scale, and
writes a sheet the user can eyeball before a single world is touched. A
distinctness test can tell you two plans differ; only a picture tells you
whether they differ in a way a player would feel.

Two invocations, both run from `backend/` with the MAIN checkout's venv:

    # 1. Solve N plans for a tier from fake manifests and sheet them.
    ../backend/.venv/Scripts/python.exe -m db.castle_grammar.sketch \
        --tier 3 --n 12 --out <dir> [--seed0 0]

    # 2. Render every cached plan of a real world (name, world dir, or a
    #    directory of *_plan.json), one PNG per fort plus a ground-floor sheet.
    ../backend/.venv/Scripts/python.exe -m db.castle_grammar.sketch \
        --world <world-name-or-path> --out <dir>

Drawing contract: north is UP (the entrance sits at y = -length/2, the SOUTH
wall, so +y is north and is drawn at the top). Rooms are filled by CLASS
colour with a dark outline and their name; doors are red ticks on the shared
wall (black when locked); stairs pairs carry an "S" at each end room on both
storeys; the entrance is a green triangle; courts are dashed; massing is a
faint grey underlay on the ground storey only, except a "wall" block (a bare
curtain), which is drawn as a hatched grey band of solid masonry.

The plan dict is read defensively: `archetype`, `storeys` and `courts` are
rendered when the new generator supplies them and fall back to the legacy
shape (`court`, max room z) when it does not.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import math
import os
import sys
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

if __package__ in (None, ""):  # script mode: `python sketch.py`
    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))))

from db.castle_grammar import doors, geometry

Rect = Sequence[float]
Plan = Mapping[str, Any]

# ---- palette -------------------------------------------------------------------

CLASS_BY_KIND: Dict[str, str] = {}
for _cls, _kinds in {
    "state": ("great_hall", "solar", "council", "war_room", "great_chamber",
              "long_gallery", "antechamber", "state_chamber", "parlour",
              "withdrawing_chamber", "library", "study"),
    "service": ("kitchen", "buttery", "pantry", "larder", "servery", "laundry",
                "bakehouse", "brewhouse", "counting", "still_room", "dairy",
                "servants_hall", "steward_room"),
    "lodging": ("family_chamber", "officer_chamber", "lodging", "guest_chamber",
                "servant_dorm", "barracks", "wardrobe", "nursery", "closet"),
    "defence": ("guard_room", "gaol", "cell", "gate_passage", "porter_lodge",
                "battlements", "armoury", "stairs", "mural_passage"),
    "sacred": ("chapel", "oratory"),
    "outdoor": ("courtyard", "kitchen_court", "inner_court", "pleasance"),
    "storage": ("undercroft", "wine_cellar", "well_chamber", "garderobe", "mews"),
}.items():
    for _k in _kinds:
        CLASS_BY_KIND[_k] = _cls

CLASS_FILL: Dict[str, str] = {
    "state": "#e8c069",        # warm ochre
    "service": "#e6d8ac",      # sand
    "lodging": "#bed5ea",      # pale blue
    "defence": "#c6c6c6",      # grey
    "sacred": "#cdb6e0",       # violet
    "outdoor": "#f4fbf4",      # hatched green, no real fill
    "storage": "#c9a686",      # brown
    "unknown": "#ffffff",
}

HATCH_COLOUR = "#4e8a4e"
ROOM_OUTLINE = "#333333"
MASSING_OUTLINE = "#bcbcbc"
CURTAIN_FILL = "#d9d9d9"       # solid curtain wall: masonry, not a room
CURTAIN_HATCH = "#7a7a7a"
DOOR_COLOUR = "#d02020"
DOOR_LOCKED_COLOUR = "#101010"
DOOR_GRAND_COLOUR = "#e06000"
DOOR_SMALL_COLOUR = "#888888"
STAIR_COLOUR = "#1c3f8f"
ENTRANCE_COLOUR = "#2e7d32"
COURT_OUTLINE = "#2e7d32"
# A boundary between two OPEN-AIR rooms is a SEAM, not a wall: a bailey cut
# into four yards, or a court and the kitchen court beside it, is one piece
# of ground to walk across. Drawn faint and dashed so the yard reads whole.
SEAM_COLOUR = "#b9b9b9"
OPEN_AIR_KINDS = frozenset({"courtyard", "inner_court", "kitchen_court",
                            "pleasance", "battlements"})
CELL_BG = "#fbfbf9"
CELL_EDGE = "#9a9a9a"
SHEET_BG = "#ffffff"
TEXT_COLOUR = "#222222"

# Layout constants, in pixels.
PAD = 12               # margin between a cell's border and the plan extent
CELL_LABEL_H = 13      # the "z 0" strip at the top of every storey cell
PLAN_HEADER_H = 17     # the per-plan header bar above its row of storeys
SHEET_HEADER_H = 24
CELL_GAP = 8
PLAN_GAP = 14
TARGET_PLAN_PX = 320.0   # the largest plan should be about this wide
MIN_SCALE = 7.0          # px per metre below which room labels stop being legible
LABEL_SIZES = (11, 10, 9, 8, 7)

_FONT_CACHE: Dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int) -> ImageFont.FreeTypeFont:
    """A cached bitmap-ish font at `size` px (PIL's bundled default)."""
    f = _FONT_CACHE.get(size)
    if f is None:
        try:
            f = ImageFont.load_default(size=size)
        except TypeError:      # very old Pillow: one fixed bitmap font
            f = ImageFont.load_default()
        _FONT_CACHE[size] = f
    return f


# ---- plan readers (every future key is optional) --------------------------------

def _court_ring(c) -> Optional[List[Tuple[float, float]]]:
    """One court entry as a ring of points.

    A court is EITHER a rect ``[x1, y1, x2, y2]`` OR a polygon
    ``[[x, y], ...]``, and at exactly four points the two are the same
    length: a quadrilateral yard (the bailey quartered into four) was read
    as a rect and ``float()`` on a point threw. Tell them apart by the
    ELEMENT's type, exactly as ``geometry.court_shape`` does."""
    if not c:
        return None
    if isinstance(c[0], (list, tuple)):
        try:
            return [(float(p[0]), float(p[1])) for p in c]
        except (TypeError, ValueError, IndexError):
            return None
    if len(c) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(v) for v in c)
    except (TypeError, ValueError):
        return None
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def plan_courts(plan: Plan) -> List[List[Tuple[float, float]]]:
    """Every court as a RING of points: the new `courts` list, else the
    legacy single `court`. A rect is expanded to its four corners."""
    courts = plan.get("courts")
    out: List[List[Tuple[float, float]]] = []
    if isinstance(courts, (list, tuple)):
        for c in courts:
            ring = _court_ring(c.get("rect") if isinstance(c, Mapping) else c)
            if ring:
                out.append(ring)
        if out:
            return out
    ring = _court_ring(plan.get("court"))
    return [ring] if ring else []


def plan_storeys(plan: Plan) -> List[int]:
    """Every z that carries a room, ascending (z = -1 included)."""
    zs = sorted({int(r["z"]) for r in plan.get("rooms", ())})
    return zs or [0]


def plan_storey_count(plan: Plan) -> int:
    """The `storeys` key when the generator supplies it, else derived."""
    n = plan.get("storeys")
    if isinstance(n, int) and n > 0:
        return n
    zs = plan_storeys(plan)
    return max(zs) + 1


def plan_archetype(plan: Plan) -> str:
    return str(plan.get("archetype") or ("quadrangle" if plan.get("court")
                                         or plan.get("courts") else "tower"))


def plan_extent(plan: Plan) -> Tuple[float, float, float, float]:
    """(x1, y1, x2, y2) covering the declared footprint AND the massing, which
    legitimately projects past it (forebuildings, apses, corner drums)."""
    w = float(plan.get("width", 0.0)) or 1.0
    l = float(plan.get("length", 0.0)) or 1.0
    x1, y1, x2, y2 = -w / 2.0, -l / 2.0, w / 2.0, l / 2.0
    for b in plan.get("massing", ()):
        x1 = min(x1, float(b["x1"]))
        y1 = min(y1, float(b["y1"]))
        x2 = max(x2, float(b["x2"]))
        y2 = max(y2, float(b["y2"]))
    for r in plan.get("rooms", ()):
        if geometry.has_shape(r):
            bx1, by1, bx2, by2 = geometry.shape_of(r).bounds
            x1, y1 = min(x1, bx1), min(y1, by1)
            x2, y2 = max(x2, bx2), max(y2, by2)
        else:
            rc = r["rect"]
            x1, y1 = min(x1, rc[0]), min(y1, rc[1])
            x2, y2 = max(x2, rc[2]), max(y2, rc[3])
    return x1, y1, x2, y2


def auto_scale(plans: Sequence[Plan], target_px: float = TARGET_PLAN_PX,
               min_scale: float = MIN_SCALE) -> float:
    """One px-per-metre for a whole sheet: the largest plan lands near
    `target_px`, but never below `min_scale` — a 3 m closet must still be able
    to carry three letters."""
    longest = 1.0
    for p in plans:
        x1, y1, x2, y2 = plan_extent(p)
        longest = max(longest, x2 - x1, y2 - y1)
    return max(min_scale, target_px / longest)


# ---- small drawing helpers ------------------------------------------------------

def _dashed_line(draw: ImageDraw.ImageDraw, ax: float, ay: float, bx: float, by: float,
                 colour: str, dash: int = 6, gap: int = 4, width: int = 1) -> None:
    length = math.hypot(bx - ax, by - ay)
    if length < 1e-6:
        return
    ux, uy = (bx - ax) / length, (by - ay) / length
    t = 0.0
    while t < length:
        t2 = min(length, t + dash)
        draw.line((ax + ux * t, ay + uy * t, ax + ux * t2, ay + uy * t2),
                  fill=colour, width=width)
        t += dash + gap


def _dashed_poly(draw: ImageDraw.ImageDraw, pts, colour: str,
                 dash: int = 6, gap: int = 4) -> None:
    """A dashed outline round a ring of PIXEL points."""
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        _dashed_line(draw, ax, ay, bx, by, colour, dash, gap)


def _as_lines(g) -> list:
    """Whatever a shapely boolean gave back, as a list of LineStrings."""
    from shapely.geometry import LineString, MultiLineString
    if g is None or g.is_empty:
        return []
    if isinstance(g, LineString):
        return [g]
    if isinstance(g, MultiLineString):
        return list(g.geoms)
    return [q for q in getattr(g, "geoms", []) if isinstance(q, LineString)]


def _draw_open_air_outline(draw: ImageDraw.ImageDraw, r, open_others, fr,
                           colour: str) -> None:
    """An open-air room's outline, with every stretch it shares with ANOTHER
    open-air room drawn as a faint dashed SEAM instead of a wall."""
    from shapely.geometry import LineString, MultiLineString
    from shapely.ops import unary_union
    shape = geometry.shape_of(r)
    bnd = LineString(list(shape.exterior.coords))
    seams = []
    for other in open_others:
        try:
            inter = bnd.intersection(geometry.shape_of(other).buffer(0.06))
        except Exception:
            continue
        if not inter.is_empty:
            seams.append(inter)
    seam = unary_union(seams) if seams else None
    try:
        solid = bnd.difference(seam) if seam is not None else bnd
    except Exception:
        solid, seam = bnd, None

    _lines = _as_lines
    for ln in _lines(solid):
        pts = [(fr.px(x), fr.py(y)) for x, y in ln.coords]
        if len(pts) >= 2:
            draw.line(pts, fill=colour, width=2)
    for ln in _lines(seam):
        pts = [(fr.px(x), fr.py(y)) for x, y in ln.coords]
        for i in range(len(pts) - 1):
            _dashed_line(draw, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                         SEAM_COLOUR, dash=4, gap=4)


def _dashed_rect(draw: ImageDraw.ImageDraw, box: Tuple[float, float, float, float],
                 colour: str, dash: int = 6, gap: int = 4) -> None:
    x1, y1, x2, y2 = box
    for (ax, ay, bx, by) in ((x1, y1, x2, y1), (x2, y1, x2, y2),
                             (x2, y2, x1, y2), (x1, y2, x1, y1)):
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-6:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        t = 0.0
        while t < length:
            t2 = min(length, t + dash)
            draw.line((ax + ux * t, ay + uy * t, ax + ux * t2, ay + uy * t2),
                      fill=colour, width=1)
            t += dash + gap


def _hatch(draw: ImageDraw.ImageDraw, box: Tuple[float, float, float, float],
           colour: str, spacing: int = 7) -> None:
    """45-degree hatching clipped to `box` (no mask, no sub-image)."""
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    h = y2 - y1
    if h <= 0 or x2 <= x1:
        return
    for k in range(x1, x2 + h + 1, spacing):
        t_lo = max(0, k - x2)
        t_hi = min(h, k - x1)
        if t_hi > t_lo:
            draw.line((k - t_lo, y1 + t_lo, k - t_hi, y1 + t_hi),
                      fill=colour, width=1)


def _hatch_shape(draw: ImageDraw.ImageDraw, shape, fr: "_Frame", colour: str,
                 spacing_px: int = 6) -> None:
    """45-degree hatching clipped to a PLAN-FRAME polygon. `_hatch` clips to
    an axis-aligned pixel box, which spills all over the yard when the band
    it is hatching is a rotated range wall."""
    from shapely.geometry import LineString
    minx, miny, maxx, maxy = shape.bounds
    step = spacing_px / max(fr.scale, 1e-6)
    h = maxy - miny
    if step <= 1e-6 or h <= 0:
        return
    c = minx - h
    while c <= maxx + 1e-9:
        seg = shape.intersection(LineString([(c, miny), (c + h, maxy)]))
        geoms = [seg] if isinstance(seg, LineString) else list(getattr(seg, "geoms", ()))
        for g in geoms:
            if isinstance(g, LineString) and g.length > 1e-6:
                draw.line([(fr.px(x), fr.py(y)) for x, y in g.coords],
                          fill=colour, width=1)
        c += step


def _wrap(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont,
          max_w: float) -> List[str]:
    lines: List[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if cur and draw.textlength(cand, font=fnt) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines


def _label_room(draw: ImageDraw.ImageDraw, name: str, box: Tuple[float, float, float, float],
                metres: Tuple[float, float], colour: str = TEXT_COLOUR,
                center: Optional[Tuple[float, float]] = None) -> None:
    """The room's name when the rect is >= 3 m on both axes, else its first
    three letters — and whichever of those actually fits the pixels."""
    x1, y1, x2, y2 = box
    cx = center[0] if center is not None else (x1 + x2) / 2.0
    cy_mid = center[1] if center is not None else (y1 + y2) / 2.0
    if center is not None:
        max_w = min(cx - x1, x2 - cx) * 2.0 - 3.0
        max_h = min(cy_mid - y1, y2 - cy_mid) * 2.0 - 2.0
    else:
        max_w, max_h = (x2 - x1) - 3.0, (y2 - y1) - 2.0
    if max_w < 8 or max_h < 7:
        return
    # "The Marshal's Chamber" is worth more than "The": when the full name
    # cannot be made to fit, drop the article before falling back to letters.
    stem = name[4:] if name.lower().startswith("the ") else name
    full = name if min(metres) >= 3.0 else stem[:3]
    for candidate in (full, stem, stem[:3]):
        for size in LABEL_SIZES:
            fnt = font(size)
            lines = _wrap(draw, candidate, fnt, max_w)
            line_h = size + 1
            if len(lines) * line_h > max_h:
                continue
            if any(draw.textlength(ln, font=fnt) > max_w for ln in lines):
                continue
            cy = cy_mid - len(lines) * line_h / 2.0
            for i, ln in enumerate(lines):
                tw = draw.textlength(ln, font=fnt)
                draw.text((cx - tw / 2.0, cy + i * line_h), ln,
                          font=fnt, fill=colour)
            return


def _door_axis(ra: Rect, rb: Rect) -> Optional[str]:
    """'h' when the shared wall runs east-west, 'v' when it runs north-south,
    None when the two rooms do not actually touch (the tick becomes a blob)."""
    eps = 0.05
    if abs(ra[3] - rb[1]) < eps or abs(rb[3] - ra[1]) < eps:
        return "h"
    if abs(ra[2] - rb[0]) < eps or abs(rb[2] - ra[0]) < eps:
        return "v"
    return None


# ---- one storey cell ------------------------------------------------------------

class _Frame:
    """Metres -> pixels for one storey cell. North (+y) is drawn UP."""

    def __init__(self, extent: Tuple[float, float, float, float], scale: float,
                 ox: float, oy: float) -> None:
        self.x0, self.y0, self.x1, self.y1 = extent
        self.scale = scale
        self.ox, self.oy = ox, oy

    def px(self, x: float) -> float:
        return self.ox + (x - self.x0) * self.scale

    def py(self, y: float) -> float:
        return self.oy + (self.y1 - y) * self.scale

    def box(self, rect: Rect) -> Tuple[float, float, float, float]:
        return (self.px(rect[0]), self.py(rect[3]),
                self.px(rect[2]), self.py(rect[1]))


def _draw_storey(draw: ImageDraw.ImageDraw, plan: Plan, z: int, fr: _Frame) -> None:
    rooms = [r for r in plan.get("rooms", ()) if int(r["z"]) == z]
    by_key = {r["key"]: r for r in plan.get("rooms", ())}
    zs = plan_storeys(plan)
    ground = min((zz for zz in zs if zz >= 0), default=zs[0])

    # Massing underlay — the ground row only, faint, beneath everything.
    has_curtain = any(str(b.get("kind")) == "wall" for b in plan.get("massing", ()))
    if z == ground:
        for b in plan.get("massing", ()):
            if str(b.get("kind")) == "wall":
                # drawn below, from the wall walk's own footprint: a "wall"
                # block's rect is in its strip's LOCAL frame, so drawing it
                # here put a faint square out in the grounds and left the
                # ring looking like it had a gap
                continue
            box = fr.box((b["x1"], b["y1"], b["x2"], b["y2"]))
            if str(b.get("shape")) == "cyl":
                draw.ellipse(box, outline=MASSING_OUTLINE, width=1)
            else:
                draw.rectangle(box, outline=MASSING_OUTLINE, width=1)

    # THE BARE CURTAIN. A "wall" massing block says this plan has stretches
    # of curtain carrying nothing but a wall walk: there is no ground-floor
    # room along them and the panel read as a hole in the ring. Draw the
    # masonry as a hatched grey band on the ground storey, on the walk's own
    # footprint one storey up — that IS the wall's line.
    if z == ground and has_curtain:
        for r in plan.get("rooms", ()):
            if str(r.get("kind")) != "battlements":
                continue
            shape = geometry.shape_of(r)
            poly_px = [(fr.px(x), fr.py(y)) for x, y in shape.exterior.coords]
            draw.polygon(poly_px, fill=CURTAIN_FILL, outline=ROOM_OUTLINE)
            _hatch_shape(draw, shape, fr, CURTAIN_HATCH, spacing_px=5)
            draw.line(poly_px + [poly_px[0]], fill=ROOM_OUTLINE, width=2)

    # Rooms: fills, outlines (outer heavy, court medium, shared light), labels.
    courts = list(plan.get("courts") or ([plan["court"]] if plan.get("court") else []))
    side_widths = {"outer": 3, "court": 2, "shared": 1}

    for r in rooms:
        rect = r["rect"]
        cls = CLASS_BY_KIND.get(str(r.get("kind")), "unknown")
        if geometry.has_shape(r):
            shape = geometry.shape_of(r)
            poly_px = [(fr.px(x), fr.py(y)) for x, y in shape.exterior.coords]
            fill_col = CLASS_FILL["outdoor"] if cls == "outdoor" else CLASS_FILL[cls]
            draw.polygon(poly_px, fill=fill_col)
        else:
            box = fr.box(rect)
            if cls == "outdoor":
                draw.rectangle(box, fill=CLASS_FILL["outdoor"])
                _hatch(draw, box, HATCH_COLOUR)
            else:
                draw.rectangle(box, fill=CLASS_FILL[cls])

    open_air = [r for r in rooms if str(r.get("kind")) in OPEN_AIR_KINDS]
    for r in rooms:
        rect = r["rect"]
        cls = CLASS_BY_KIND.get(str(r.get("kind")), "unknown")
        outline_col = HATCH_COLOUR if cls == "outdoor" else ROOM_OUTLINE
        if str(r.get("kind")) in OPEN_AIR_KINDS:
            _draw_open_air_outline(draw, r, [o for o in open_air if o is not r],
                                   fr, outline_col)
            continue
        if geometry.has_shape(r):
            shape = geometry.shape_of(r)
            poly_px = [(fr.px(x), fr.py(y)) for x, y in shape.exterior.coords]
            draw.polygon(poly_px, outline=outline_col, width=2)
        else:
            box = fr.box(rect)
            left, top, right, bottom = box
            other_rects = [other["rect"] for other in rooms if other is not r]
            sides = geometry.classify_sides(rect, other_rects, courts)
            side_lines = {
                "N": (left, top, right, top),
                "S": (left, bottom, right, bottom),
                "E": (right, top, right, bottom),
                "W": (left, top, left, bottom),
            }
            for side in sorted(geometry.SIDES, key=lambda s: side_widths.get(sides.get(s, "shared"), 1)):
                w = side_widths.get(sides.get(side, "shared"), 1)
                draw.line(side_lines[side], fill=outline_col, width=w)

    for r in rooms:
        rect = r["rect"]
        if geometry.has_shape(r):
            shape = geometry.shape_of(r)
            centroid = shape.centroid
            center_px = (fr.px(centroid.x), fr.py(centroid.y))
            bx1, by1, bx2, by2 = shape.bounds
            box = fr.box((bx1, by1, bx2, by2))
            if r.get("poly"):
                metres = (bx2 - bx1, by2 - by1)
            else:
                metres = (rect[2] - rect[0], rect[3] - rect[1])
            _label_room(draw, str(r.get("name") or r["key"]), box, metres, center=center_px)
        else:
            box = fr.box(rect)
            _label_room(draw, str(r.get("name") or r["key"]), box,
                        (rect[2] - rect[0], rect[3] - rect[1]))

    # Courts, dashed, on every storey (they are open shafts).
    # ...but the line where one court meets the NEXT is a seam, not an edge:
    # a bailey quartered into four yards is one piece of ground.
    court_rings = plan_courts(plan)
    if court_rings:
        from shapely.geometry import LineString as _LS, Polygon as _Poly
        c_polys = []
        for ring in court_rings:
            try:
                q = _Poly(ring)
                c_polys.append(q if q.is_valid else q.buffer(0))
            except Exception:
                c_polys.append(None)
        for i, ring in enumerate(court_rings):
            edge = _LS(list(ring) + [ring[0]])
            for j, q in enumerate(c_polys):
                if j == i or q is None or q.is_empty:
                    continue
                try:
                    edge = edge.difference(q.buffer(0.06))
                except Exception:
                    pass
            for ln in _as_lines(edge):
                pts = [(fr.px(x), fr.py(y)) for x, y in ln.coords]
                for k in range(len(pts) - 1):
                    _dashed_line(draw, pts[k][0], pts[k][1], pts[k + 1][0], pts[k + 1][1],
                                 COURT_OUTLINE)

    # Doors: a tick on the shared wall scaled by kind from doors.HALF_W.
    for d in plan.get("doors", ()):
        ra, rb = by_key.get(d["a"]), by_key.get(d["b"])
        if not ra or not rb or z not in (int(ra["z"]), int(rb["z"])):
            continue
        kind = str(d.get("kind") or "normal")
        if d.get("locked"):
            colour = DOOR_LOCKED_COLOUR
        elif kind == "grand":
            colour = DOOR_GRAND_COLOUR
        elif kind == "small":
            colour = DOOR_SMALL_COLOUR
        elif kind == "portal":
            colour = DOOR_COLOUR
        else:
            colour = DOOR_COLOUR

        half = doors.HALF_W.get(kind, doors.HALF_W["normal"]) * fr.scale
        x, y = fr.px(float(d["x"])), fr.py(float(d["y"]))
        axis = _door_axis(ra["rect"], rb["rect"])
        if axis == "h":
            draw.line((x - half, y, x + half, y), fill=colour, width=2)
        elif axis == "v":
            draw.line((x, y - half, x, y + half), fill=colour, width=2)
        else:
            draw.rectangle((x - 2, y - 2, x + 2, y + 2), fill=colour)

    # Stairs: an "S" token or a spiral glyph for small/shaped stair rooms.
    fnt = font(10)
    for pair in plan.get("stairs", ()):
        for key in pair[:2]:
            r = by_key.get(key)
            if not r or int(r["z"]) != z:
                continue
            rect = r["rect"]
            short_side = min(abs(float(rect[2]) - float(rect[0])),
                             abs(float(rect[3]) - float(rect[1])))
            if geometry.has_shape(r) or short_side <= 3.4:
                # Small spiral: 1.5-turn polyline around the centroid
                if geometry.has_shape(r):
                    c = geometry.shape_of(r).centroid
                    cx, cy = fr.px(float(c.x)), fr.py(float(c.y))
                else:
                    cx = fr.px((float(rect[0]) + float(rect[2])) / 2.0)
                    cy = fr.py((float(rect[1]) + float(rect[3])) / 2.0)
                turns = 1.5
                steps = 24
                pts = []
                for i in range(steps + 1):
                    t = i / steps
                    th = t * turns * 2.0 * math.pi
                    rad = 1.0 + t * 5.0
                    pts.append((cx + rad * math.cos(th), cy + rad * math.sin(th)))
                draw.line(pts, fill=STAIR_COLOUR, width=1)
            else:
                box = fr.box(rect)
                # In the room's NW corner, not its centroid: a disc on the
                # centroid sits straight on top of the room's own name.
                x = min((box[0] + box[2]) / 2.0, box[0] + 7)
                y = min((box[1] + box[3]) / 2.0, box[1] + 7)
                draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill="#ffffff",
                             outline=STAIR_COLOUR, width=1)
                draw.text((x - 3, y - 6), "S", font=fnt, fill=STAIR_COLOUR)

    # Entrance: a green triangle at the south wall, pointing in (north).
    ent = plan.get("entrance") or {}
    ent_room = by_key.get(ent.get("room"))
    if ent_room is not None and int(ent_room["z"]) == z and "x" in ent:
        ex, ey = fr.px(float(ent["x"])), fr.py(float(ent["y"]))
        b, h = max(3.0, 0.9 * fr.scale), max(5.0, 1.6 * fr.scale)
        draw.polygon(((ex - b, ey), (ex + b, ey), (ex, ey - h)),
                     fill=ENTRANCE_COLOUR)


# ---- public renderers -----------------------------------------------------------

def plan_header(plan: Plan, issues: Sequence[str]) -> str:
    w = float(plan.get("width", 0.0))
    l = float(plan.get("length", 0.0))
    ok = "OK" if not issues else f"{len(issues)} issues"
    return (f"t{plan.get('tier', '?')} {plan_archetype(plan)} "
            f"S{plan_storey_count(plan)} {w:.0f}x{l:.0f}m "
            f"seed {plan.get('seed', '?')} validate:{ok}")


def render_plan(plan: Plan, scale: float, *,
                zs: Optional[Sequence[int]] = None,
                issues: Optional[Sequence[str]] = None,
                extent: Optional[Tuple[float, float, float, float]] = None
                ) -> Image.Image:
    """One plan as a header bar over a row of storey cells, z ascending
    (z = -1 first), all at `scale` px per metre, north up."""
    issues = list(issues if issues is not None else ())
    storeys = list(zs) if zs is not None else plan_storeys(plan)
    ext = extent or plan_extent(plan)
    pw = max(1, int(math.ceil((ext[2] - ext[0]) * scale)))
    ph = max(1, int(math.ceil((ext[3] - ext[1]) * scale)))
    cell_w, cell_h = pw + 2 * PAD, ph + 2 * PAD + CELL_LABEL_H
    width = len(storeys) * cell_w + (len(storeys) - 1) * CELL_GAP
    img = Image.new("RGB", (max(width, 260), PLAN_HEADER_H + cell_h), SHEET_BG)
    draw = ImageDraw.Draw(img)

    draw.text((2, 3), plan_header(plan, issues), font=font(11),
              fill="#7a1d1d" if issues else TEXT_COLOUR)
    if issues:
        draw.text((2, PLAN_HEADER_H + cell_h - 11), "; ".join(issues)[:160],
                  font=font(8), fill="#7a1d1d")

    for i, z in enumerate(storeys):
        cx = i * (cell_w + CELL_GAP)
        cy = PLAN_HEADER_H
        draw.rectangle((cx, cy, cx + cell_w - 1, cy + cell_h - 1),
                       fill=CELL_BG, outline=CELL_EDGE, width=1)
        draw.text((cx + 4, cy + 2), f"z {z}" + ("  (N up)" if i == 0 else ""),
                  font=font(10), fill="#555555")
        fr = _Frame(ext, scale, cx + PAD, cy + CELL_LABEL_H + PAD)
        _draw_storey(draw, plan, z, fr)
    return img


def render_sheet(plans: Sequence[Plan], cols: int, *,
                 scale: Optional[float] = None,
                 issues: Optional[Sequence[Sequence[str]]] = None,
                 title: str = "",
                 ground_only: bool = False) -> Image.Image:
    """A grid of plan rows: `cols` plans across, every plan at one shared
    scale so two castles can be compared by eye."""
    if not plans:
        return Image.new("RGB", (320, 60), SHEET_BG)
    scale = scale if scale is not None else auto_scale(plans)
    cols = max(1, int(cols))
    extent = (min(plan_extent(p)[0] for p in plans),
              min(plan_extent(p)[1] for p in plans),
              max(plan_extent(p)[2] for p in plans),
              max(plan_extent(p)[3] for p in plans))
    tiles: List[Image.Image] = []
    for i, plan in enumerate(plans):
        zs = None
        if ground_only:
            storeys = plan_storeys(plan)
            zs = [min((z for z in storeys if z >= 0), default=storeys[0])]
        tiles.append(render_plan(plan, scale, zs=zs, extent=extent,
                                 issues=(issues[i] if issues else None)))
    tile_w = max(t.width for t in tiles)
    tile_h = max(t.height for t in tiles)
    rows = int(math.ceil(len(tiles) / cols))
    sheet = Image.new("RGB",
                      (cols * tile_w + (cols + 1) * PLAN_GAP,
                       SHEET_HEADER_H + rows * (tile_h + PLAN_GAP) + PLAN_GAP),
                      SHEET_BG)
    draw = ImageDraw.Draw(sheet)
    title_w = draw.textlength(title, font=font(13)) if title else 0.0
    if title:
        draw.text((PLAN_GAP, 6), title, font=font(13), fill=TEXT_COLOUR)
    legend = _legend_text()
    legend_w = draw.textlength(legend, font=font(9))
    lx = sheet.width - legend_w - PLAN_GAP
    if lx > PLAN_GAP + title_w + 20:          # else it would overwrite the title
        draw.text((lx, 8), legend, font=font(9), fill="#555555")
    for i, tile in enumerate(tiles):
        cx = PLAN_GAP + (i % cols) * (tile_w + PLAN_GAP)
        cy = SHEET_HEADER_H + (i // cols) * (tile_h + PLAN_GAP)
        sheet.paste(tile, (cx, cy))
    return sheet


def _legend_text() -> str:
    return ("state=ochre service=sand lodging=blue defence=grey "
            "sacred=violet storage=brown court=hatched | door=red tick "
            "locked=black S=stairs")


# ---- modes ----------------------------------------------------------------------

def _summary_line(tag: str, plan: Plan, issues: Sequence[str]) -> str:
    return (f"{tag}: archetype={plan_archetype(plan)} "
            f"storeys={plan_storey_count(plan)} "
            f"{float(plan.get('width', 0)):.1f}x{float(plan.get('length', 0)):.1f}m "
            f"rooms={len(plan.get('rooms', ()))} issues={len(issues)}")


def solve_tier(tier: int, n: int, seed0: int = 0
               ) -> Tuple[List[Plan], List[List[str]]]:
    """N plans for one tier from `test_castle_plan.fake_manifest` rosters."""
    from db import castle_plan
    from db.test_castle_plan import fake_manifest

    plans: List[Plan] = []
    issues: List[List[str]] = []
    for k in range(n):
        seed = seed0 + k
        manifest = fake_manifest(tier, seed)
        plan = castle_plan.solve_plan(f"sketch_{tier}_{seed}", manifest, {},
                                      faith_id=None)
        plans.append(plan)
        issues.append(list(castle_plan.validate_plan(plan)))
        print(_summary_line(f"T{tier} seed {seed}", plan, issues[-1]), flush=True)
    return plans, issues


def resolve_plan_dir(world: str) -> str:
    """A world name, a world directory, or a directory of *_plan.json."""
    from db import world_paths

    if os.path.isdir(world):
        if glob.glob(os.path.join(world, "*_plan.json")):
            return world
        nested = os.path.join(world, "assets", "tier3")
        if os.path.isdir(nested):
            return nested
        return world
    return world_paths.tier3_dir(world)


def load_world_plans(plan_dir: str) -> List[Plan]:
    plans: List[Plan] = []
    for path in sorted(glob.glob(os.path.join(plan_dir, "*_plan.json"))):
        try:
            with open(path, "r", encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError) as exc:
            print(f"  skipped {os.path.basename(path)}: {exc}", flush=True)
            continue
        if isinstance(plan, dict) and plan.get("rooms"):
            plan.setdefault("fort_id", os.path.basename(path)[:-len("_plan.json")])
            plans.append(plan)
    return plans


def _run_tier(tier: int, n: int, out_dir: str, seed0: int, cols: int,
              plan_px: float) -> int:
    plans, issues = solve_tier(tier, n, seed0)
    scale = auto_scale(plans, target_px=plan_px)
    today = datetime.date.today().isoformat()
    sheet = render_sheet(plans, cols, scale=scale, issues=issues,
                         title=f"tier {tier}  n={n}  seed0={seed0}  "
                               f"{scale:.1f} px/m  {today}")
    path = os.path.join(out_dir, f"tier{tier}_sheet.png")
    sheet.save(path)
    print(f"wrote {path} ({sheet.width}x{sheet.height}, {scale:.2f} px/m)",
          flush=True)
    return sum(1 for i in issues if i)


def _run_world(world: str, out_dir: str, cols: int, plan_px: float) -> int:
    from db import castle_plan

    plan_dir = resolve_plan_dir(world)
    print(f"plan dir: {plan_dir}", flush=True)
    plans = load_world_plans(plan_dir)
    if not plans:
        print("no *_plan.json found", flush=True)
        return 0
    scale = auto_scale(plans, target_px=plan_px)
    bad = 0
    all_issues: List[List[str]] = []
    for plan in plans:
        try:
            issues = list(castle_plan.validate_plan(plan))
        except Exception as exc:                        # a stale cached shape
            issues = [f"validate raised: {exc}"]
        all_issues.append(issues)
        bad += 1 if issues else 0
        fort = str(plan.get("fort_id", "fort"))
        print(_summary_line(fort, plan, issues), flush=True)
        img = render_plan(plan, scale, issues=issues)
        path = os.path.join(out_dir, f"{fort}.png")
        img.save(path)
    today = datetime.date.today().isoformat()
    sheet = render_sheet(plans, cols, scale=scale, issues=all_issues,
                         ground_only=True,
                         title=f"world {os.path.basename(plan_dir.rstrip(os.sep))}"
                               f"  n={len(plans)}  ground floors  "
                               f"{scale:.1f} px/m  {today}")
    path = os.path.join(out_dir, "world_sheet.png")
    sheet.save(path)
    print(f"wrote {len(plans)} plan PNGs and {path}", flush=True)
    return bad


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m db.castle_grammar.sketch",
        description="Render castle plans to PNG contact sheets (the epic's "
                    "review gate). Run from backend/.")
    ap.add_argument("--tier", type=int, help="solve N plans for this tier")
    ap.add_argument("--n", type=int, default=12, help="plans per tier (mode 1)")
    ap.add_argument("--seed0", type=int, default=0, help="first fort seed")
    ap.add_argument("--world", help="world name, world dir, or a dir of *_plan.json")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--cols", type=int, default=2, help="plans across a sheet")
    ap.add_argument("--plan-px", type=float, default=TARGET_PLAN_PX,
                    dest="plan_px",
                    help="target px for the largest plan (floored at "
                         f"{MIN_SCALE:g} px/m so labels stay legible)")
    args = ap.parse_args(list(argv) if argv is not None else None)

    if not args.world and not args.tier:
        ap.error("give --tier or --world")
    os.makedirs(args.out, exist_ok=True)
    if args.world:
        return 1 if _run_world(args.world, args.out, args.cols, args.plan_px) else 0
    return 1 if _run_tier(args.tier, args.n, args.out, args.seed0, args.cols,
                          args.plan_px) else 0


if __name__ == "__main__":
    sys.exit(main())
