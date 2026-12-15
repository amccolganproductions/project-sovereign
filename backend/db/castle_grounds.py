"""
Castle grounds — the walkable bailey around a Fortification POI.

`build_castle_grounds_layout` emits the exact same layout-JSON shape the
settlement pipeline uses (assets/tier3/{id}_layout.json), so the whole lazy
machinery — /api/world/settlement, /lot materialization, the tier-3 renderer,
link sanitizing — works on castles unchanged. New `shape` values mark the
non-enterable set pieces: "wall" | "tower" | "gate" | "well" | "garden".

When a CastlePlan exists (it is built before the grounds — see
ensure_poi_grounds_layout), the bailey scales with the fort's tier and the
Keep lot takes the plan's real footprint, so the household-sized keep and
its grounds always agree.

`upgrade_legacy_castles` migrates fortification keeps built before the
current plan version: interiors are razed and regenerated from a fresh
CastlePlan; occupants and the ruler's seat are untouched. Anything that
POINTED INTO a doomed room is dealt with before the raze (a muster standing
in it, items lying in it), and the beds are dealt again straight after.
"""
import sys
import os
import copy
import json
import math
import time
import zlib
import random


NON_ENTERABLE_SHAPES = {"wall", "tower", "gate", "well", "garden", "moat"}

GROUNDS_SIZE = 100.0  # legacy default when no plan exists

# --- the template ring (the classic 100x100, positions stretched by k) -----
# Its drums and its gatehouse keep their size at every k; only where they
# stand scales. The curtain runs are derived from those faces (see
# `_template_ring`): scaled with k, as they once were, they fell 3.5 * (k - 1)
# short of every drum — 2.74 m open at each corner of a k 1.78 bailey (the
# user, 2026-09-25: "a gap for invaders to enter!").
TEMPLATE_LO = 17.0            # the ring's lines, in template units (x k)
TEMPLATE_HI = 83.0
TEMPLATE_TOWER = 7.0          # a corner drum's diameter, metres
TEMPLATE_GATE = (10.0, 8.0)   # the gatehouse, metres (w along the curtain, l through it)
TEMPLATE_WALL_T = 2.5

# --- big-keep geometry (see build_castle_grounds_layout) -------------------
KEEP_CLEAR_MARGIN = 3.0   # breathing room kept around the keep footprint
MOAT_WIDTH = 4.0          # the OLD inner moat's band (cached layouts' lots)
MOAT_REACH = MOAT_WIDTH + 0.8  # keep face -> outer edge of the moat band
ROAD_GAP = 1.0            # a road stops this far short of stone or water
RING_INNER = 0.20         # the curtain band: lots live strictly between these
RING_OUTER = 0.80
# Lots that may be shoved about. The keep, the walls, the towers, the
# gatehouse and the moat are all placed FROM the keep and never move.
MOVABLE_SHAPES = {"rect", "well", "garden"}
# A king's road that has to turn along the keep's front to reach an
# off-centre door runs this far clear of the stone: half the client's
# king's-road ribbon (SettlementTier ROAD_WIDTH.kings_road = 5.4) and a margin.
APPROACH_CLEAR = 3.5
# Massing boxes closer than this along the entrance ray are one building (a
# porch built against the hall face, a forebuilding over a keep's front).
DOOR_TOUCH = 0.05


def keep_exterior_door(entrance, massing):
    """The keep's EXTERIOR door, in the plan frame (rooms centred on (0, 0),
    plan y running to grounds z): where the plan's entrance, walked OUT of
    the keep, leaves the union of its massing blocks.

    The plan's `entrance` is where the entrance ROOM meets the outside of the
    ROOMS — and a porch or forebuilding is massing, not a room, so on a
    hall-and-tower it is the back face of the gate porch, against the hall,
    and on a tower keep it is inside the forebuilding: the door stood inside
    a stone box and could not be seen (look bench, 2026-09-23). The castle
    grammar puts every entrance on the plan's south side, facing the gate
    (castle_grammar/sketch.py draws it as a triangle at the south wall,
    pointing in), so out is -y. Walk -y from the entrance through every block
    that covers it — blocks touching within DOOR_TOUCH count as one building
    — and the door is the face where the last one ends. A round tower is its
    inscribed circle. An entrance no block covers is already outside: it is
    returned as it is. Returns (x, y) or None without an entrance.

    The SERVED massing (db/keep_dims.shell_massing) is walked on its real
    outlines: a block that carries its polygon (`sides`) or its turn (`yaw`)
    is crossed where that shape is, and every face stands where the storey
    views' outward wall face does — so the door lands on the GROWN facade.
    Plain blocks (the cached plan's, the road's) are read exactly as ever."""
    try:
        ex, ey = float(entrance[0]), float(entrance[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    spans = []   # (y_lo, y_hi) each block covers along the line x = ex
    for m in massing or []:
        try:
            x1, x2 = float(m["x1"]), float(m["x2"])
            y1, y2 = float(m["y1"]), float(m["y2"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (x1 - 1e-6 <= ex <= x2 + 1e-6):
            continue
        corners = _served_corners(m)
        if corners:
            span = _vertical_span(corners, ex)
            if span is not None:
                spans.append(span)
            continue
        if m.get("shape") == "cyl":
            cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            r = min(x2 - x1, y2 - y1) / 2.0
            half = r * r - (ex - cx) ** 2
            if half <= 0.0:
                continue
            half = math.sqrt(half)
            y1, y2 = cy - half, cy + half
        spans.append((y1, y2))
    y = ey
    moved = True
    while moved:
        moved = False
        for lo, hi in spans:
            if lo < y - 1e-6 and hi >= y - DOOR_TOUCH:
                y = lo
                moved = True
    return (round(ex, 3), round(y, 3))


def _served_corners(m):
    """A served block's outline corners when it carries its real shape (a
    regular polygon: `sides`, `centre`, `radius`, `rot` in degrees; a turned
    box: `yaw` in degrees, `centre`, `length`, `depth`), else None."""
    try:
        if m.get("sides") and m.get("centre") and m.get("radius"):
            n = int(m["sides"])
            cx, cy = float(m["centre"][0]), float(m["centre"][1])
            R, rot = float(m["radius"]), math.radians(float(m.get("rot", 0.0)))
            return [(cx + R * math.cos(rot + 2 * math.pi * k / n),
                     cy + R * math.sin(rot + 2 * math.pi * k / n)) for k in range(n)]
        if m.get("yaw") is not None and m.get("centre") and m.get("length"):
            cx, cy = float(m["centre"][0]), float(m["centre"][1])
            t = math.radians(float(m["yaw"]))
            ux, uy = math.cos(t), math.sin(t)
            vx, vy = -uy, ux
            hl, hd = float(m["length"]) / 2.0, float(m["depth"]) / 2.0
            return [(cx + ux * hl * a + vx * hd * b, cy + uy * hl * a + vy * hd * b)
                    for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    return None


def _vertical_span(corners, x):
    """(y_lo, y_hi) where the vertical line at `x` crosses a convex polygon,
    or None when it misses."""
    ys = []
    n = len(corners)
    for k in range(n):
        (ax, ay), (bx, by) = corners[k], corners[(k + 1) % n]
        if abs(bx - ax) < 1e-9:
            if abs(ax - x) < 1e-9:
                ys += [ay, by]
            continue
        t = (x - ax) / (bx - ax)
        if -1e-9 <= t <= 1 + 1e-9:
            ys.append(ay + (by - ay) * t)
    if len(ys) < 2:
        return None
    return (min(ys), max(ys))


def _lot(name, district, x, z, w, l, angle, shape):
    return {
        "x": x, "z": z, "name": name, "district": district,
        "w": w, "l": l, "angle": angle, "shape": shape, "structure_id": "",
    }


def _template_ring(k, c, lo=None, hi=None, outline=None):
    """The template's curtain ring for a bailey stretched by k about the
    centre c: the gatehouse, the five runs, the four corner drums — OR, when
    ``outline`` is a ``curtain.curtain_outline`` dict from ``would_be_curtain``,
    the exact gatehouse(s), wall runs and tower drums of that curtain in the
    bailey frame about ``(c, c)``."""
    if (
        isinstance(outline, dict)
        and outline.get("mode") != "template"
        and outline.get("runs")
    ):
        lots = []
        for gx, gy, gw, gl, ang in outline.get("gates") or ():
            lots.append(
                _lot(
                    "Gatehouse",
                    "Castle",
                    round(c + float(gx), 3),
                    round(c + float(gy), 3),
                    round(float(gw), 3),
                    round(float(gl), 3),
                    round(float(ang), 3),
                    "gate",
                )
            )
        wall_t = float(outline.get("wall_thickness") or TEMPLATE_WALL_T)
        for ax, ay, bx, by, t_w in outline.get("runs") or ():
            dx = float(bx) - float(ax)
            dy = float(by) - float(ay)
            ln = math.hypot(dx, dy)
            if ln < 0.25:
                continue
            th = float(t_w) if float(t_w) > 0.0 else wall_t
            w_lot = max(ln, th + 0.05)
            l_lot = min(th, w_lot - 0.05)
            ang = round(math.degrees(math.atan2(dy, dx)) % 360.0, 3)
            mx = (float(ax) + float(bx)) / 2.0
            my = (float(ay) + float(by)) / 2.0
            lots.append(
                _lot(
                    "Curtain Wall",
                    "Castle",
                    round(c + mx, 3),
                    round(c + my, 3),
                    round(w_lot, 3),
                    round(l_lot, 3),
                    ang,
                    "wall",
                )
            )
        for tx, ty, td in outline.get("towers") or ():
            d_lot = max(float(td), 3.0)
            lots.append(
                _lot(
                    "Tower",
                    "Castle",
                    round(c + float(tx), 3),
                    round(c + float(ty), 3),
                    round(d_lot, 3),
                    round(d_lot, 3),
                    0,
                    "tower",
                )
            )
        return lots

    if lo is None:
        lo = TEMPLATE_LO * k
    if hi is None:
        hi = TEMPLATE_HI * k
    r = TEMPLATE_TOWER / 2.0
    gw, gl = TEMPLATE_GATE
    t = TEMPLATE_WALL_T
    return [
        _lot("Gatehouse", "Castle", c, lo, gw, gl, 0, "gate"),
        # Curtain wall circuit (south split around the gatehouse).
        _lot("Curtain Wall", "Castle", (lo + r + c - gw / 2.0) / 2.0, lo, (c - gw / 2.0) - (lo + r), t, 0, "wall"),
        _lot("Curtain Wall", "Castle", (c + gw / 2.0 + hi - r) / 2.0, lo, (hi - r) - (c + gw / 2.0), t, 0, "wall"),
        _lot("Curtain Wall", "Castle", c, hi, (hi - r) - (lo + r), t, 0, "wall"),
        _lot("Curtain Wall", "Castle", lo, c, (hi - r) - (lo + r), t, 90, "wall"),
        _lot("Curtain Wall", "Castle", hi, c, (hi - r) - (lo + r), t, 90, "wall"),
        _lot("Tower", "Castle", lo, lo, TEMPLATE_TOWER, TEMPLATE_TOWER, 0, "tower"),
        _lot("Tower", "Castle", hi, lo, TEMPLATE_TOWER, TEMPLATE_TOWER, 0, "tower"),
        _lot("Tower", "Castle", lo, hi, TEMPLATE_TOWER, TEMPLATE_TOWER, 0, "tower"),
        _lot("Tower", "Castle", hi, hi, TEMPLATE_TOWER, TEMPLATE_TOWER, 0, "tower"),
    ]


def _run_axis(lot):
    """A curtain lot's run: (unit direction, length, thickness) in the layout
    frame — along its longer side (the client's curtainWall: alongX = w >= l),
    turned by its angle as the client turns it (Frame(x, z, -angle))."""
    w, l = float(lot["w"]), float(lot["l"])
    t = math.radians(float(lot.get("angle", 0.0) or 0.0))
    if w >= l:
        return (math.cos(t), math.sin(t)), w, l
    return (-math.sin(t), math.cos(t)), l, w


def repair_template_curtain(buildings):
    """A cached template ring's runs, each made to meet its neighbours' faces:
    (a new list — every lot the same object but the runs that moved, which
    are fresh copies — and how many moved).

    A run's end meets the nearest drum (a disc of radius (w + l) / 4 about the
    lot's centre) or gatehouse (its rect) that stands on the run's own line
    beyond that end's side of the run's centre: the run is re-laid from that
    face to the other end's. An end with nothing on its line keeps where it
    was. IDEMPOTENT: a ring that already meets (a layout built since the
    formula was mended, or any bailey at k = 1) comes back untouched — every
    run within a millimetre is left as it is, object and all. Only the
    template's lots are read or moved (the "Curtain Wall" runs, the "Tower"
    drums, the gatehouse): a walled plan's curtain is its own massing."""
    walls = [(i, b) for i, b in enumerate(buildings)
             if b.get("shape") == "wall" and b.get("name") == "Curtain Wall"]
    if not walls:
        return list(buildings), 0
    stops = [b for b in buildings
             if (b.get("shape") == "tower" and b.get("name") == "Tower") or b.get("shape") == "gate"]
    out = list(buildings)
    moved = 0
    for i, w in walls:
        (ux, uz), ln, _T = _run_axis(w)
        cx, cz = float(w["x"]), float(w["z"])
        lo, hi = -ln / 2.0, ln / 2.0
        best = {-1: None, 1: None}   # side -> t of the nearest face on that side
        for s in stops:
            sx, sz = float(s["x"]) - cx, float(s["z"]) - cz
            along = sx * ux + sz * uz
            off = -sx * uz + sz * ux
            if abs(off) > 0.5:
                continue
            if s.get("shape") == "tower":
                half = (float(s["w"]) + float(s["l"])) / 4.0
            else:
                # the gatehouse's half extent along this run
                t = math.radians(float(s.get("angle", 0.0) or 0.0))
                ax, az = math.cos(t), math.sin(t)
                half = abs(ax * ux + az * uz) * float(s["w"]) / 2.0 + abs(-az * ux + ax * uz) * float(s["l"]) / 2.0
            side = 1 if along > 0 else -1
            face = along - side * half
            if side * face < 0:
                continue      # the stop straddles the run's centre: not an end
            if best[side] is None or side * face < side * best[side]:
                best[side] = face
        nlo = best[-1] if best[-1] is not None else lo
        nhi = best[1] if best[1] is not None else hi
        if abs(nlo - lo) < 1e-3 and abs(nhi - hi) < 1e-3:
            continue
        mid = (nlo + nhi) / 2.0
        nw = dict(w)
        nw["x"] = round(cx + ux * mid, 6)
        nw["z"] = round(cz + uz * mid, 6)
        if float(w["w"]) >= float(w["l"]):
            nw["w"] = round(nhi - nlo, 6)
        else:
            nw["l"] = round(nhi - nlo, 6)
        out[i] = nw
        moved += 1
    return out, moved


def _lot_half(lot):
    """Axis-aligned half-extents of a lot's rect. Template angles are right
    angles, so a 90/270 lot simply swaps w and l."""
    w, l = float(lot["w"]), float(lot["l"])
    if int(round(float(lot["angle"]))) % 180 == 90:
        w, l = l, w
    return w / 2.0, l / 2.0


def _hits_box(lot, cx, cz, hw, hl):
    """Does this lot's rect overlap an axis-aligned box (centre, half-extents)?"""
    ew, el = _lot_half(lot)
    return abs(float(lot["x"]) - cx) < hw + ew and abs(float(lot["z"]) - cz) < hl + el


_UNSET = object()
_GATE_SIDE_DEG = {"S": 0.0, "E": 90.0, "N": 180.0, "W": 270.0}


def _shove_outward(lot, c, hw, hl, size, ring_lo=None, ring_hi=None):
    """Push a lot straight out along the ray from the bailey centre until its
    rect clears the keep box (half-extents hw/hl about c) AND still sits
    inside the curtain ring. True if a spot was found, False if it must be
    cut — there is simply no courtyard left on that side."""
    ew, el = _lot_half(lot)
    dx, dz = float(lot["x"]) - c, float(lot["z"]) - c
    d = math.hypot(dx, dz)
    if d < 1e-6:
        dx, dz, d = 0.0, -1.0, 1.0   # dead centre: send it south, toward the gate
    dx, dz = dx / d, dz / d

    lo = RING_INNER * size if ring_lo is None else float(ring_lo)
    hi = RING_OUTER * size if ring_hi is None else float(ring_hi)
    # How far the ray may run before the rect pokes through the wall band.
    t_max = float("inf")
    for dd, half in ((dx, ew), (dz, el)):
        if dd > 1e-9:
            t_max = min(t_max, (hi - half - c) / dd)
        elif dd < -1e-9:
            t_max = min(t_max, (lo + half - c) / dd)
        elif not (lo + half <= c <= hi - half):
            return False   # too fat for the ring on the axis it cannot travel

    # Clearing on EITHER axis is enough; take the nearer of the two that fits.
    cands = []
    if abs(dx) > 1e-9:
        cands.append((hw + ew) / abs(dx) + 0.05)
    if abs(dz) > 1e-9:
        cands.append((hl + el) / abs(dz) + 0.05)
    for t in sorted(cands):
        if t <= t_max:
            lot["x"] = c + dx * t
            lot["z"] = c + dz * t
            return True
    return False


def _lot_poly(lot, grow=0.0):
    """Footprint polygon of ``lot`` in the layout frame (client Frame(x, z, -angle))."""
    from shapely.geometry import Polygon

    t = math.radians(float(lot.get("angle", 0.0) or 0.0))
    cs, sn = math.cos(t), math.sin(t)
    hw = float(lot["w"]) / 2.0 + float(grow)
    hl = float(lot["l"]) / 2.0 + float(grow)
    x, z = float(lot["x"]), float(lot["z"])
    return Polygon([
        (x + lx * cs - lz * sn, z + lx * sn + lz * cs)
        for lx, lz in ((-hw, -hl), (hw, -hl), (hw, hl), (-hw, hl))
    ])


def _fallback_reserved_curtain(k, c, keep_hw, keep_hl):
    """Fallback reserved curtain band (today's template ring in Keep-centred coords)
    when ``would_be_curtain`` cannot compute a grammar curtain for a plan."""
    from shapely import affinity
    from shapely.geometry import Polygon, box as sbox
    from shapely.geometry.polygon import orient
    from shapely.ops import unary_union
    from db.castle_grammar.curtain import _canonical_ring

    lo = TEMPLATE_LO * k
    hi = TEMPLATE_HI * k
    min_half = max(float(keep_hw), float(keep_hl)) + 6.0
    if (c - lo) < min_half:
        half = min(max(c - 5.0, min_half), c - 4.0)
        if half > 0.0:
            lo = c - half
            hi = c + half
    ring_lots = _template_ring(k, c, lo=lo, hi=hi)
    band_geom = unary_union(
        [affinity.translate(_lot_poly(b), -c, -c) for b in ring_lots]
    ).buffer(0)
    enclosure = sbox(lo - c, lo - c, hi - c, hi - c).union(band_geom).buffer(0)

    enc_polys = [enclosure] if enclosure.geom_type == "Polygon" else [
        g for g in getattr(enclosure, "geoms", ()) if g.geom_type == "Polygon"
    ]
    outlines = []
    for p_enc in enc_polys:
        p_ccw = orient(Polygon(p_enc.exterior), 1.0)
        ring = _canonical_ring(p_ccw.exterior.coords, 0.0, 0.0)
        if len(ring) >= 3:
            outlines.append(ring)
    outlines.sort(key=lambda r: (r[0][0], r[0][1], len(r)))

    band_polys = [band_geom] if band_geom.geom_type == "Polygon" else [
        g for g in getattr(band_geom, "geoms", ()) if g.geom_type == "Polygon"
    ]
    band = []
    for p_b in band_polys:
        p_ccw = orient(p_b, 1.0)
        outer_r = _canonical_ring(p_ccw.exterior.coords, 0.0, 0.0)
        if len(outer_r) < 3:
            continue
        holes = []
        for hole in p_ccw.interiors:
            hr = _canonical_ring(hole.coords, 0.0, 0.0)
            if len(hr) >= 3:
                holes.append(hr)
        holes.sort(key=lambda r: (r[0][0], r[0][1], len(r)))
        band.append({"outer": outer_r, "holes": holes})
    band.sort(key=lambda b: (b["outer"][0][0], b["outer"][0][1]))

    runs = []
    towers = []
    gates = []
    for b in ring_lots:
        sh = b.get("shape")
        if sh == "wall":
            (ux, uz), ln, th = _run_axis(b)
            bx0, bz0 = float(b["x"]) - c, float(b["z"]) - c
            pa = (round(bx0 - ux * ln / 2.0, 2), round(bz0 - uz * ln / 2.0, 2))
            pb = (round(bx0 + ux * ln / 2.0, 2), round(bz0 + uz * ln / 2.0, 2))
            if pa > pb:
                pa, pb = pb, pa
            runs.append([pa[0], pa[1], pb[0], pb[1], round(float(th), 2)])
        elif sh == "tower":
            towers.append([
                round(float(b["x"]) - c, 2),
                round(float(b["z"]) - c, 2),
                round(float(b["w"]), 2),
            ])
        elif sh == "gate":
            gates.append([
                round(float(b["x"]) - c, 2),
                round(float(b["z"]) - c, 2),
                round(float(b["w"]), 2),
                round(float(b["l"]), 2),
                round(float(b.get("angle", 0.0) or 0.0), 2),
            ])
    runs.sort()
    towers.sort()
    gates.sort()

    cb = band_geom.bounds
    eb = enclosure.bounds
    rc_dict = {
        "outlines": outlines,
        "band": band,
        "runs": runs,
        "towers": towers,
        "gates": gates,
        "bbox": [round(cb[0], 2), round(cb[1], 2), round(cb[2], 2), round(cb[3], 2)],
        "enclosure_bbox": [round(eb[0], 2), round(eb[1], 2), round(eb[2], 2), round(eb[3], 2)],
        "wall_thickness": float(TEMPLATE_WALL_T),
        "mode": "template",
    }
    return rc_dict, ring_lots


def _reserved_band_geom(c, rc, ring_lots, pad=0.35):
    """Shapely keep-out geometry (in layout coords) for an unwalled keep's reserved curtain."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    parts = []
    if isinstance(rc, dict):
        for piece in rc.get("band") or ():
            outer = [(c + float(x), c + float(y)) for x, y in (piece.get("outer") or ())]
            if len(outer) < 3:
                continue
            holes = [
                [(c + float(x), c + float(y)) for x, y in h]
                for h in (piece.get("holes") or ())
                if len(h) >= 3
            ]
            p = Polygon(outer, holes).buffer(0)
            if not p.is_empty:
                parts.append(p)
    for rl in ring_lots or ():
        parts.append(_lot_poly(rl))
    if not parts:
        return None
    u = unary_union(parts).buffer(0)
    return u.buffer(float(pad)) if (not u.is_empty and pad > 0.0) else u


def _keep_clear_geom(c, keep_hw, keep_hl, massing):
    """Shapely keep-out geometry for the Keep lot and its massing blocks."""
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    parts = [sbox(c - keep_hw, c - keep_hl, c + keep_hw, c + keep_hl)]
    for m in massing or ():
        if m.get("kind") == "wall":
            continue
        try:
            x1, x2 = float(m["x1"]), float(m["x2"])
            y1, y2 = float(m["y1"]), float(m["y2"])
            parts.append(
                sbox(
                    c + x1 - KEEP_CLEAR_MARGIN,
                    c + y1 - KEEP_CLEAR_MARGIN,
                    c + x2 + KEEP_CLEAR_MARGIN,
                    c + y2 + KEEP_CLEAR_MARGIN,
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return unary_union(parts).buffer(0)


def _place_movable_clear(
    movable, buildings, c, size, keep_geom, rc_geom, poi_name, keep_w, keep_l,
):
    """Deterministically keep every movable courtyard lot clear of the Keep,
    the reserved curtain band, and already-placed movable lots."""
    from shapely.ops import unary_union

    obs_parts = [g for g in (keep_geom, rc_geom) if g is not None and not g.is_empty]
    forbidden = unary_union(obs_parts).buffer(0) if obs_parts else None
    placed = []
    edge_margin = 2.5

    def _fits(cand_lot, p_union):
        poly = _lot_poly(cand_lot)
        bx1, bz1, bx2, bz2 = poly.bounds
        if (
            bx1 < edge_margin
            or bz1 < edge_margin
            or bx2 > size - edge_margin
            or bz2 > size - edge_margin
        ):
            return None
        if forbidden is not None and poly.intersects(forbidden):
            return None
        if p_union is not None and poly.intersects(p_union):
            return None
        return poly

    angle_offsets = (
        0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75,
        90, -90, 105, -105, 120, -120, 135, -135, 150, -150, 165, -165, 180,
    )

    for b in list(movable):
        p_union = unary_union(placed).buffer(0) if placed else None
        poly0 = _fits(b, p_union)
        if poly0 is not None:
            placed.append(poly0.buffer(0.5))
            continue

        x0, z0 = float(b["x"]), float(b["z"])
        dx, dz = x0 - c, z0 - c
        r0 = math.hypot(dx, dz)
        th0 = math.atan2(dz, dx) if r0 > 1e-6 else (-math.pi / 2.0)

        cands = []
        max_r = max(size * 0.68, r0 + 24.0)
        step_n = int(max_r / 2.0) + 1
        for s_i in range(1, step_n + 1):
            delta = 2.0 * s_i
            for r_try in (r0 - delta, r0 + delta):
                if 4.0 <= r_try <= max_r:
                    cands.append((
                        c + r_try * math.cos(th0),
                        c + r_try * math.sin(th0),
                    ))

        ring_cands = []
        r_hi = int(size * 0.68)
        for d_deg in angle_offsets:
            th = th0 + math.radians(d_deg)
            cs, sn = math.cos(th), math.sin(th)
            for r_try in range(6, max(7, r_hi + 1), 3):
                cx, cz = c + r_try * cs, c + r_try * sn
                dist2 = (cx - x0) ** 2 + (cz - z0) ** 2
                ring_cands.append((round(dist2, 3), abs(d_deg), r_try, cx, cz))
        ring_cands.sort()
        for _d2, _ad, _rt, cx, cz in ring_cands:
            cands.append((cx, cz))

        chosen_poly = None
        for cx, cz in cands:
            b["x"] = round(cx, 3)
            b["z"] = round(cz, 3)
            poly_try = _fits(b, p_union)
            if poly_try is not None:
                chosen_poly = poly_try
                break

        if chosen_poly is not None:
            placed.append(chosen_poly.buffer(0.5))
        else:
            b["x"], b["z"] = x0, z0
            print(
                f"[castle_grounds] {poi_name}: no room for "
                f"{b['name']} beside a {keep_w:.0f}x{keep_l:.0f} keep "
                f"in a {size:.0f} bailey — lot dropped"
            )
            buildings.remove(b)
            movable.remove(b)


def _clip_road(seg, cx, cz, hw, hl):
    """Trim a road segment back to a blocked box rather than let it run
    through the keep (and its moat): an approach stops at the near edge, a
    spur that springs from under the keep starts at the far one. Returns the
    segment, or None when the box swallows the whole of it."""
    x1, z1 = float(seg["x1"]), float(seg["z1"])
    dx, dz = float(seg["x2"]) - x1, float(seg["z2"]) - z1
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((x1, dx, cx - hw, cx + hw), (z1, dz, cz - hl, cz + hl)):
        if abs(d) < 1e-9:
            if p < lo or p > hi:
                return seg          # parallel and outside this slab: no crossing
            continue
        ta, tb = (lo - p) / d, (hi - p) / d
        if ta > tb:
            ta, tb = tb, ta
        t0, t1 = max(t0, ta), min(t1, tb)
        if t0 > t1:
            return seg              # misses the box entirely
    if t0 <= 1e-9 and t1 >= 1.0 - 1e-9:
        return None                 # every inch of it lies under the keep
    if t0 <= 1e-9:                  # begins inside: walk the start out
        seg["x1"], seg["z1"] = x1 + dx * t1, z1 + dz * t1
        kept = 1.0 - t1
    else:                           # runs in from outside: stop at the edge
        seg["x2"], seg["z2"] = x1 + dx * t0, z1 + dz * t0
        kept = t0
    if math.hypot(dx * kept, dz * kept) < 2.0:
        return None                 # what is left is a stub, not a track
    return seg


# --- (P4c C5) the paths of a castle on its ground ---------------------------
PATH_CELL = 1.5          # the router grid, metres
PATH_POCKET = 5.0        # the gate's own ground is open whatever the stone round it
PATH_BAND_PAD_M = 2.0    # an unwalled keep's paths keep this far off its reserved curtain band
LOOP_GAP_M = 25.0        # (S3) two branch ends this near, clear between, close the ward's loop
DOOR_STAND = 1.8         # a path ends this far in front of a door
KING_CLEAR_M = 3.7       # (KR) the king's road's half-width (5.4 m as the client lays it) + 1 m off any building
GATE_ROOMS = ("gate_passage", "outer_gate", "barbican_gate")
PATH_CART_GRADE = 0.15   # (PLAN_T T3c, AM3) a cart's grade (castle_paths_probe's CART_GRADE)
PATH_SLOPE_COST = 3.0    # a step's cost x (1 + this x (grade / cart grade - 1/2)) past half a cart's grade
PATH_ROUTE_GRADE = 0.12  # (paths-landscape) a rule-2 step steeper than this on the smoothed ground (its floored ward exempt)
PATH_STEEP_COST = 10.0   # costs x (1 + this x (overshoot / cart grade)^2): where cut and fill cannot hold the grade, the way bends
FORE_SIZES = ((9.0, 5.4), (7.0, 5.4), (9.0, 4.05), (5.4, 5.4), (7.0, 4.05), (5.4, 4.05), (4.0, 5.4), (4.0, 4.05))
#                        # (paths-landscape) a forecourt's (depth, half-width) before the gate or door, the largest that fits
KR_HALF_W = 2.7          # the king's road's half-width as the client paves it (5.4 m)


def _reserved_gates(c, rc, gate_deg=0.0):
    """((x, z), (nx, nz)) in layout coords for each gate of a reserved curtain `rc`."""
    from shapely.geometry import LineString, Point, Polygon

    if not isinstance(rc, dict):
        return []
    gates = [g for g in (rc.get("gates") or ()) if len(g) >= 2]
    if not gates and rc.get("outlines"):
        gb = math.radians(float(gate_deg or 0.0))
        W = Polygon([(float(x), float(z)) for x, z in rc["outlines"][0]]).exterior
        p = W.interpolate(W.project(Point(math.sin(gb) * 500.0, -math.cos(gb) * 500.0)))
        gates = [[p.x, p.y]]
    runs = [(float(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in (rc.get("runs") or ())
            if len(r) >= 4 and math.hypot(float(r[2]) - float(r[0]), float(r[3]) - float(r[1])) > 0.25]
    out = []
    for g in gates:
        gx, gz = float(g[0]), float(g[1])
        col = [r for r in runs if abs((gx - r[0]) * -(r[3] - r[1]) + (gz - r[1]) * (r[2] - r[0])) <= 3.5 * math.hypot(r[2] - r[0], r[3] - r[1])]
        if col:
            ax, az, bx, bz = min(col, key=lambda r: LineString([(r[0], r[1]), (r[2], r[3])]).distance(Point(gx, gz)))
            ln = math.hypot(bx - ax, bz - az) or 1.0
            nx, nz = -(bz - az) / ln, (bx - ax) / ln
        else:
            t = math.radians(float(g[4])) if len(g) >= 5 else math.radians(float(gate_deg or 0.0))
            nx, nz = (-math.sin(t), math.cos(t)) if len(g) >= 5 else (math.sin(t), -math.cos(t))
        out.append(((c + gx, c + gz), (nx, nz)))
    return out


def _site_roads(size, c, plan, buildings, keep_lot, massing, door, rc_curtain=None, moat_massing=None, built_level=None,
                probe=False, nat=None):
    """(P4c C5) The road network of a castle with a site: ONE tree grown from the real gate
    (the curtain's gate passage; unwalled, the approach side of the ground) to the keep door
    (walled: the court the house opens on) and to every outbuilding's door, plus the approach
    from the gate out to the seat town (joined) or the county road's bearing (alone). A shortest-
    path tree on a 2 m grid: never through stone, a building or the moat's water (but over it
    at the gate and the door, where the bridge is), kept on the buildable ground where the
    ground allows (a door the buildable ground does not reach is reached over the rest, off
    it; a door stone walls in is left unreached). Runs of the tree are simplified between its
    forks, so every segment meets the next. Pure; its own seeded nothing: no rng. Returns the
    roads, or None when nothing could be laid (the caller keeps the template). `probe` (Q1, the
    lots' reach): the gate's approach and the keep's way in only, and the field a door's lane walks
    (see _site_lots) in place of the roads. `nat` (PLAN_T T3c, R5): the natural ground; a step's cost
    grows with its grade past half a cart's (PATH_SLOPE_COST), so the paths take the gentler ground."""
    import heapq

    import numpy as np
    import shapely
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import nearest_points, unary_union

    from db import castle_moat as cm

    st = plan["site"]
    rd = st["reading"]
    sh = st.get("shift") or [0.0, 0.0]
    n = int(size // PATH_CELL) + 1
    xs = np.arange(n) * PATH_CELL
    X, Z = np.meshgrid(xs, xs)
    cell = lambda p: (min(n - 1, max(0, int(round(p[1] / PATH_CELL)))), min(n - 1, max(0, int(round(p[0] / PATH_CELL)))))
    node_xy = lambda rc: (rc[1] * PATH_CELL, rc[0] * PATH_CELL)

    bp = Polygon(rd["buildable"][0], rd["buildable"][1:]).buffer(0)
    bp = affinity.translate(bp, sh[0], sh[1])
    if not bp.intersects(Point(c, c).buffer(8.0)):
        bp = Polygon([(0, 0), (size, 0), (size, size), (0, size)])    # a fort on the brink: the whole square, rough
    stone = list(cm.massing_parts(keep_lot, [m for m in massing if m.get("kind") != "gate"]))
    stone += [_lot_poly(b) for b in buildings if b.get("shape") in ("wall", "tower")]
    doors = []          # (name, exact end, outward unit vector) of every outbuilding's door
    for b in buildings:
        if b.get("shape") == "rect" and b["name"] != "Keep":
            t = math.radians(float(b.get("angle", 0.0) or 0.0))
            ox, oz = math.sin(t), -math.cos(t)
            hl = float(b["l"]) / 2.0
            doors.append((b["name"], (b["x"] + ox * (hl + DOOR_STAND), b["z"] + oz * (hl + DOOR_STAND)), (ox, oz)))
    lots = [_lot_poly(b, 1.2) for b in buildings if b["name"] != "Keep" and b.get("shape") not in ("wall", "tower", "gate")]
    band_keepout = band_tight = band_hard = None
    if isinstance(rc_curtain, dict) and rc_curtain.get("band"):
        gate_cuts = [g for (gx, gz), (nx, nz) in _reserved_gates(c, rc_curtain, rd.get("gate_deg") or 0.0)
                     for g in (Point(gx, gz).buffer(PATH_POCKET),
                               LineString([(gx - nx * 12.0, gz - nz * 12.0), (gx + nx * 12.0, gz + nz * 12.0)]).buffer(2.6))]
        gate_way = unary_union(gate_cuts) if gate_cuts else None
        cut_w = lambda g: g.difference(gate_way) if (g is not None and gate_way is not None) else g
        band_keepout = cut_w(_reserved_band_geom(c, rc_curtain, [], pad=PATH_BAND_PAD_M))
        band_tight = cut_w(_reserved_band_geom(c, rc_curtain, [], pad=1.1))
        band_hard = cut_w(_reserved_band_geom(c, rc_curtain, [], pad=0.0))
    gate_axes = _reserved_gates(c, rc_curtain, rd.get("gate_deg") or 0.0) if isinstance(rc_curtain, dict) else []
    gate_half = max([float(g[3]) / 2.0 for g in ((rc_curtain or {}).get("gates") or ()) if len(g) >= 4] or [2.5])
    passage = {}        # (Q2) a built gatehouse's passage cells -> their points on its axis
    solid_g = unary_union([g.buffer(0.9) for g in stone] + lots + ([band_keepout] if band_keepout is not None else []))

    # (PLAN_CT CT-7, D8/S6; the user: "It goes out of the wall and back in again", "blasting through houses") a rule-2
    # seat in its town lays no king's road of its own past its gate's stem: the town's gate street (the joint's
    # `gate_way`, mouth first, through the frame by castle_fit.ensure) is its road, welded to the stem's end. The lots'
    # reach (`probe`) keeps the castle's own approach, but from the same gate: the one the street comes to (`gmouth`)
    gw = (st.get("joint") or {}).get("gate_way")
    gw = LineString([(float(q[0]) + sh[0], float(q[1]) + sh[1]) for q in gw]) if gw and len(gw) >= 2 else None
    gmouth, gw = (gw.coords[0] if gw is not None else None), (gw if not probe else None)

    # the gate (root of the tree) and the keep's end
    # (bugs-1124 L2: Kingsmere's two crossed bridges) a RING_ARCHES courtyard castle is walled at birth with plan['curtain']
    # false (castle_plan.py: walled_at_birth): its gatehouse is a gate stem too - one bridge, root outside the water
    from db.castle_grammar.curtain import RING_ARCHES as _RA
    import os as _o; _OFF = _o.environ.get("L2_OFF", "")
    walled_gate = bool((plan.get("curtain") or (plan.get("archetype") in _RA and "d" not in _OFF)) and (plan.get("entrance") or {}).get("room") in GATE_ROOMS)
    ent = plan.get("entrance") or {}
    court = plan.get("court")
    if walled_gate and isinstance(court, (list, tuple)) and len(court) == 4 and not isinstance(court[0], (list, tuple)):
        keep_end = (c + (court[0] + court[2]) / 2.0, c + (court[1] + court[3]) / 2.0)
        if solid_g.contains(Point(keep_end)):     # the court's middle is under a range: the nearest open point of the court
            spots = [(c + court[0] + 1.5 * i, c + court[1] + 1.5 * j) for i in range(1, int((court[2] - court[0]) / 1.5))
                     for j in range(1, int((court[3] - court[1]) / 1.5))]
            spots = [q for q in spots if not solid_g.buffer(0.5).contains(Point(q))]
            if spots:
                keep_end = min(spots, key=lambda q: math.hypot(q[0] - keep_end[0], q[1] - keep_end[1]))
        root = (c + float(ent["x"]), c + float(ent["y"]))
        ux, uz = root[0] - keep_end[0], root[1] - keep_end[1]
        un = math.hypot(ux, uz) or 1.0
        out_dir = (ux / un, uz / un)
        # (P4c look fix L2/L4) the way out of the gate is square to its wall (one bridge, met head
        # on); inside a curtain the ward's path ends at the house's face nearest the gate
        ward = cm._enclosure(cm.massing_parts(keep_lot, massing))
        ward = max(getattr(ward, "geoms", [ward]), key=lambda q: q.area) if ward is not None else None
        if ward is not None and ward.geom_type == "Polygon":
            W = ward.exterior
            # (bugs-1124 L2: Kingsmere's bridge ran off at 37 degrees) the gate hole is a recess cut in the ward's line: the
            # chord 1.5 m either side of the root's nearest point rode the recess's chamfer, so the stem left slanted.
            # The normal is that of the nearest straight run of the wall (3 m or more), the face the gate is cut in
            s0 = W.project(Point(root))
            a_, b_ = W.interpolate(max(0.0, s0 - 1.5)), W.interpolate(min(W.length, s0 + 1.5))
            nx, nz = -(b_.y - a_.y), b_.x - a_.x
            runs = [(W.coords[i], W.coords[i + 1]) for i in range(len(W.coords) - 1)
                    if math.dist(W.coords[i], W.coords[i + 1]) >= 3.0]
            if runs and plan.get("archetype") in _RA:     # (a ring house only, its gate cut in the house's own line - a curtain gate keeps the chord - and only where the chord is slanted 25 degrees or more off that face)
                r0_, r1_ = min(runs, key=lambda r_: LineString(r_).distance(Point(root)))
                rx, rz = -(r1_[1] - r0_[1]), r1_[0] - r0_[0]
                if abs(nx * rx + nz * rz) < 0.9 * (math.hypot(nx, nz) * math.hypot(rx, rz)):
                    nx, nz = rx, rz
            nn = math.hypot(nx, nz) or 1.0
            nx, nz = nx / nn, nz / nn
            if ward.contains(Point(root[0] + nx * (3.0 if "b" in _OFF else 6.0), root[1] + nz * (3.0 if "b" in _OFF else 6.0))):     # (6 m: past a gate block's 3.2 m porch)
                nx, nz = -nx, -nz
            out_dir = (nx, nz)
        if any(m.get("kind") == "wall" for m in massing):
            # (the open ground a door's stand off the house nearest the gate, past the gate's own pocket)
            ring_h = _house_geom(keep_lot, massing).buffer(DOOR_STAND, join_style=2)
            ring_h = max(getattr(ring_h, "geoms", [ring_h]), key=lambda q: q.area).exterior
            spots = [ring_h.interpolate(float(s)) for s in range(int(ring_h.length))]
            sg3 = solid_g.buffer(0.3)
            spots = [(q.x, q.y) for q in spots if not sg3.contains(q)]
            spots = [q for q in spots if math.hypot(q[0] - root[0], q[1] - root[1]) > PATH_POCKET + 1.5] or spots
            if spots:
                keep_end = min(spots, key=lambda q: math.hypot(q[0] - root[0], q[1] - root[1]))
    elif door is not None:
        keep_end = (c + door[0], c + door[1] - DOOR_STAND)
        if band_hard is not None:      # (S5) a house filling its line: the door's stand kept inside it (off its drums)
            t_, ring_ = DOOR_STAND, unary_union([band_hard] + [_lot_poly(b, 0.3) for b in buildings if b.get("shape") in ("wall", "tower")])
            while t_ > 0.4 and ring_.contains(Point(keep_end[0], c + door[1] - t_)):
                t_ -= 0.2
            keep_end = (keep_end[0], c + door[1] - t_)
        bearing = math.radians(float(rd.get("gate_deg", 0.0)))
        out_dir = (math.sin(bearing), -math.cos(bearing))
        root = None
        if gate_axes and band_hard is not None:
            # (KR K1/K3, 11-16) a reserved line: the road's root is its gate (aimed at the road's bearing,
            # curtain._site_ring), left square to its run on a stem as a walled castle's - so the gate, the
            # stem, its bridge and the gatehouse built there later share one bearing
            gfar = (c + math.sin(bearing) * size, c - math.cos(bearing) * size)
            if gmouth is not None:      # (CT-7) the line's gate the town's street comes to: its mouth's
                gfar = gmouth
            (gx, gz), (nx, nz) = min(gate_axes, key=lambda g_: math.dist(g_[0], gfar))
            if (gx - c) * nx + (gz - c) * nz < 0.0:
                nx, nz = -nx, -nz
            root, out_dir = (gx, gz), (nx, nz)
        sq = Polygon([(0, 0), (size, 0), (size, size), (0, size)]).buffer(-3.0)
        turns = (0, 20, -20, 40, -40, 70, -70, 110, -110, 150, -150, 180)
        # (KR) the buildable ground only on the approach side: past 40 degrees off it, the open ground at the
        # gate's bearing - a root round the far side sent the king's road all round the house to its gate
        for ground, clear, tns in (() if root is not None else (
                (bp, solid_g.buffer(1.5), turns[:5]), (sq, solid_g.buffer(1.5), turns), (sq, solid_g, turns))):
            for turn in tns:    # the approach side: the first open ground
                tb = bearing + math.radians(turn)
                for r in range(int(0.47 * size), int(math.hypot(float(plan['width']), float(plan['length'])) / 2.0) + 2, -2):
                    q = (c + math.sin(tb) * r, c - math.cos(tb) * r)
                    if ground.contains(Point(q)) and not clear.contains(Point(q)):
                        root, out_dir = q, (math.sin(tb), -math.cos(tb))
                        break
                if root is not None:
                    break
            if root is not None:
                break
        if root is None:
            return None
    else:
        return None
    jg = (st.get("joint") or {}).get("gate")
    far = (jg[0] + sh[0], jg[1] + sh[1]) if jg else (c + out_dir[0] * size, c + out_dir[1] * size)

    # the moat's water: crossed only along the gate's and the door's bridges
    wet = wet_raw = None
    try:
        mini = _with_ring({"buildings": buildings, "size": size, "roads": [], **({"reserved_curtain": rc_curtain} if rc_curtain else {}),
                           **({"curtain_level": built_level} if built_level else {})}, plan, nat, moat_massing)
        moat, _r = cm.build_moat(mini, plan, moat_massing)
        wet = wet_raw = cm.water_shape(moat) if moat else None
    except Exception:       # the moat is the serve's; a throw here must not unlay the paths
        wet = wet_raw = None
    # a moat (or ditch) round the reserved line, outside it: the keep's way in is the gate's, over
    # the gate's bridge, never a knee and a bridge of its own (S6: the built ring's line once built)
    res_ = (cm._built_ring(mini, plan) or cm._reserved(mini)) if (wet_raw is not None and rc_curtain) else None
    moat_out = res_ is not None and not wet_raw.intersects(res_[0])
    if wet is not None:
        bridges = [LineString([root, (root[0] + out_dir[0] * 30, root[1] + out_dir[1] * 30)]).buffer(3.0)]
        if not walled_gate and not moat_out:     # the keep's own door, facing -z, over its moat
            bridges.append(LineString([keep_end, (keep_end[0], keep_end[1] - 30)]).buffer(3.0))
        if not walled_gate:
            # (a moat round the reserved line, outside it: crossed square to the line at its gate)
            bridges += [LineString([(gx - nx * 15.0, gz - nz * 15.0), (gx + nx * 15.0, gz + nz * 15.0)]).buffer(3.0)
                        for (gx, gz), (nx, nz) in _reserved_gates(c, rc_curtain, rd.get("gate_deg") or 0.0)]
        wet_full = wet.buffer(2.8)      # (look fix: a 4 m road kept off the water by its half-width too)
        wet = wet_full.difference(unary_union(bridges))     # the main roads cross it on the bridges; branches never do
    else:
        wet_full = None
    good = shapely.contains_xy(bp, X, Z)
    ends = [("keep", keep_end)] + [(d[0], d[1]) for d in doors]
    fr = bool(st.get("floor_rule"))     # (paths-landscape: a rule-2 castle's ways are graded, its king's road ends broad)
    fblock = unary_union([solid_g] + ([wet_full] if wet_full is not None else [])) if fr else None
    sq1_ = Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)])
    fores = []          # (paths-landscape) the king's road's forecourt: [(near end, far end, half-width)]

    def forecourt(G, u, s_max):
        """(paths-landscape; the user: "a pathetic little trickle by the door") the forecourt before the gate or door G,
        facing out along u: from where the way out first runs clear at its width (past a gatehouse's drums, a moat's
        bank; at most s_max out), the largest FORE_SIZES clear of stone, lots, the line's band and the water."""
        s0 = {}
        for D, hw in FORE_SIZES:
            if hw not in s0:
                s = 0.0
                while s <= s_max and fblock.intersects(LineString([(G[0] + u[0] * s - u[1] * hw, G[1] + u[1] * s + u[0] * hw),
                                                                  (G[0] + u[0] * s + u[1] * hw, G[1] + u[1] * s - u[0] * hw)])):
                    s += 0.5
                s0[hw] = s
            if s0[hw] > s_max:
                continue
            a = (G[0] + u[0] * s0[hw], G[1] + u[1] * s0[hw])
            b = (a[0] + u[0] * D, a[1] + u[1] * D)
            rect = LineString([a, b]).buffer(hw, cap_style=2)
            if sq1_.contains(rect) and not rect.intersects(fblock):
                return a, b, hw
        return None

    def fore_strips():
        """(paths-landscape) a forecourt's side strips, the king's road's width each, flanking its axis: paved as one."""
        out = []
        for a, b, hw in fores:
            L_ = math.dist(a, b)
            ux, uz = (b[0] - a[0]) / L_, (b[1] - a[1]) / L_
            for off in (hw - KR_HALF_W, KR_HALF_W - hw):
                out.append(((a[0] - uz * off, a[1] + ux * off), (b[0] - uz * off, b[1] + ux * off)))
        return out

    def open_mask(geom, band=None):
        m = shapely.contains_xy(geom, X, Z)
        for blk in massing:     # a gate block is an opening in the stone, wider than the 2 m grid can thread
            if blk.get("kind") == "gate":
                m &= ~shapely.contains_xy(shapely.geometry.box(c + float(blk["x1"]) - 1.2, c + float(blk["y1"]) - 1.2,
                                                               c + float(blk["x2"]) + 1.2, c + float(blk["y2"]) + 1.2), X, Z)
        for (gx, gz), (nx, nz) in (gate_axes if built_level else ()):
            # (R2-R3, Q2) a built gatehouse's passage, its drums' feet pressing on it: its axis open through
            # the gatehouse and on only while the stone still closes it, never a cell past open ground
            for s_ in (1.0, -1.0):
                for k_ in range(0 if s_ > 0 else 1, 15):
                    cc = cell((gx + s_ * nx * 0.5 * k_, gz + s_ * nz * 0.5 * k_))
                    if not m[cc] and 0.5 * k_ > gate_half:
                        break
                    m[cc] = False
                    px_, pz_ = node_xy(cc)
                    t_ = (px_ - gx) * nx + (pz_ - gz) * nz
                    passage[cc] = (gx + nx * t_, gz + nz * t_)
        for rm in plan.get("rooms") or []:    # a gate passage cuts through its range: the house's own gate is a way in
            if rm.get("kind") == "gate_passage" and "yaw" not in rm and rm.get("rect"):
                x0, z0, x1, z1 = (float(v) for v in rm["rect"])
                m &= ~shapely.contains_xy(shapely.geometry.box(c + x0 - 0.8, c + z0 - 0.8, c + x1 + 0.8, c + z1 + 0.8), X, Z)
        r_pock = 1.7 if band_hard is not None else PATH_POCKET
        m &= ~(((X - root[0]) ** 2 + (Z - root[1]) ** 2) <= r_pock ** 2)
        m[0, :] = m[-1, :] = m[:, 0] = m[:, -1] = True
        for _nm, q in ends:     # a door's own ground is open
            m &= ~(((X - q[0]) ** 2 + (Z - q[1]) ** 2) <= 1.7 ** 2)
        if band_hard is not None:
            m |= shapely.contains_xy(band_hard if band is None else band, X, Z)
            m[cell(root)] = False
            for _nm, q in ends:
                m[cell(q)] = False
        return ~m

    loose = open_mask(unary_union([solid_g] + ([wet] if wet is not None else [])))
    strict = loose & good
    strict[cell(root)] = True
    if wet_full is not None:       # a branch (not the gate road or the keep's) keeps out of the water altogether
        loose_b = open_mask(unary_union([solid_g, wet_full]))
        strict_b = loose_b & good
        strict_b[cell(root)] = True
    else:
        loose_b, strict_b = loose, strict
    # a door the template stood a lane's width from stone or another lot: a narrower lane (0.6 m off each)
    # (S1: a lane never crosses the water - bridges are the king's road's; a track reaches the far
    # bank from the road over the bridge)
    wet_lane = wet_raw.buffer(1.4) if (band_tight is not None and wet_raw is not None) else wet_full
    lane_parts = [g.buffer(0.3) for g in stone] + [_lot_poly(b, 0.3) for b in buildings
                  if b["name"] != "Keep" and b.get("shape") not in ("wall", "tower", "gate")] + (
                  [wet_lane] if wet_lane is not None else [])
    lane_g = unary_union(lane_parts + ([band_tight] if band_tight is not None else []))
    # (the keep's way in, a king's road, at a lane's width too - but over the gate's bridge)
    main_parts = (lane_parts[:-1] + [wet_lane.difference(unary_union(bridges))]) if moat_out else lane_parts
    tight = open_mask(lane_g)
    tight_main = open_mask(unary_union(main_parts + ([band_tight] if band_tight is not None else []))) if moat_out else tight
    r0 = cell(root)
    tree, edges, kings, exact = {r0}, set(), set(), {r0: root}
    zc = None
    if nat is not None:     # (T3c) the natural ground at the router's cells
        from scipy import ndimage
        zc = ndimage.map_coordinates(nat, [Z, X], order=1, mode="nearest").tolist()
    zg = zgf = None
    if nat is not None and fr:
        # (paths-landscape) the ground as the grading reads it (smoothed); the floored ward is level enough as it is
        from scipy import ndimage
        zg = ndimage.map_coordinates(ndimage.gaussian_filter(np.asarray(nat, dtype=np.float64), 2.0), [Z, X], order=1, mode="nearest")
        zgf = zg.tolist()
        wd = None
        if plan.get("curtain") and any(m.get("kind") == "wall" for m in massing):
            wd = cm._enclosure(cm.massing_parts(keep_lot, massing))
        elif isinstance(rc_curtain, dict) and rc_curtain.get("outlines"):
            wd = Polygon([(c + float(x), c + float(z)) for x, z in rc_curtain["outlines"][0]]).buffer(0)
        if wd is not None and not wd.is_empty:
            zg[shapely.contains_xy(wd, X, Z)] = np.nan
        zg = zg.tolist()
    g_ok = good.tolist()

    def route(allowed, tgt, src=None, pen=None):
        """Cheapest way from ANY cell of the tree so far (or of `src`) to `tgt` (so a branch leaves
        the nearest road, never runs beside it); the cells from the tgt back to the tree, or None.
        `pen` (KR): a cell's cost factor (a king's road's near a wall)."""
        dist = np.full((n, n), np.inf)
        par = {}
        heap = [(0.0, c0) for c0 in (src or tree)]
        for c0 in (src or tree):
            dist[c0] = 0.0
        while heap:
            d, (i, j) = heapq.heappop(heap)
            if (i, j) == tgt:
                walk = [tgt]
                while walk[-1] in par:
                    walk.append(par[walk[-1]])
                return walk
            if d > dist[i, j]:
                continue
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    a, b = i + di, j + dj
                    if (di or dj) and 0 <= a < n and 0 <= b < n and allowed[a, b]:
                        h_ = math.hypot(di, dj)
                        w = h_ * (1.0 if g_ok[a][b] else 3.0)
                        if zc is not None:
                            gr = abs(zc[a][b] - zc[i][j]) / (h_ * PATH_CELL)
                            if gr > 0.5 * PATH_CART_GRADE:
                                w *= 1.0 + PATH_SLOPE_COST * (gr / PATH_CART_GRADE - 0.5)
                        if zg is not None:      # (paths-landscape: too steep to grade - it bends; NaN, the ward: never)
                            o_ = abs(zg[a][b] - zg[i][j]) / (h_ * PATH_CELL) - PATH_ROUTE_GRADE
                            if o_ > 0.0:
                                w *= 1.0 + PATH_STEEP_COST * (o_ / PATH_CART_GRADE) ** 2
                        if pen is not None:
                            w *= pen[a][b]
                        if d + w < dist[a, b]:
                            dist[a, b] = d + w
                            par[(a, b)] = (i, j)
                            heapq.heappush(heap, (d + w, (a, b)))
        return (dist, par) if tgt is None else None

    def straight(p, q, king, on=False):
        """(P4c look fix L4) a straight run of cells p -> q joined to the tree: the gate's stem out
        over the moat, the keep door's bridge. Its far cell. `on` (paths-landscape, a forecourt's axis): its cells'
        points on its line (onl), so it is served straight."""
        L = max(1e-6, math.hypot(q[0] - p[0], q[1] - p[1]))
        cs = []
        for k in range(int(2.0 * L / PATH_CELL) + 2):
            f = min(1.0, k * PATH_CELL / 2.0 / L)
            cc = cell((p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f))
            if not cs or cs[-1] != cc:
                cs.append(cc)
                if on:
                    onl[cc] = (p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f)
        tree.update(cs)
        for a, b in zip(cs, cs[1:]):
            edges.add((min(a, b), max(a, b)))
            if king:
                kings.add((min(a, b), max(a, b)))
        exact[cs[-1]] = q
        return cs[-1]

    onl = {}        # (KR K2) a pulled run's cells -> their points on its straight line

    def pull(walk):
        """(KR K2) the king's road's outer leg string-pulled: from each corner straight on to the farthest
        cell of its walk it sees over open ground (the walk's own cells, or the clear open grid), no steeper
        than a cart's grade or the steps it replaces - so the road meets the edge in one run, never a stair
        of grid steps. Its cells, each run's on its line (onl). An unwalled keep's (a walled castle's as before)."""
        if len(walk) < 3 or walled_gate:
            return walk
        P = [node_xy(v) for v in walk]
        own = set(walk)

        def cells_of(i, j):
            L = max(1e-6, math.dist(P[i], P[j]))
            cs = []
            for k in range(int(2.0 * L / PATH_CELL) + 2):
                f = min(1.0, k * PATH_CELL / 2.0 / L)
                cc = cell((P[i][0] + (P[j][0] - P[i][0]) * f, P[i][1] + (P[j][1] - P[i][1]) * f))
                if not cs or cs[-1] != cc:
                    cs.append(cc)
            return cs

        # (paths-landscape) rule 2 reads the smoothed ground, and a walk's grade along its own length: a way that
        # wiggles or swings across the fall to ease its climb is never pulled straight down it
        zp = zgf if zgf is not None else zc

        def grade(cs, k=3, along=False):     # (over k steps, ~6 m: the grade a cart feels, not a 2 m cell's bump)
            run = lambda i_, j_: (sum(math.hypot(p_[0] - q_[0], p_[1] - q_[1]) for p_, q_ in zip(cs[i_:j_], cs[i_ + 1:j_ + 1]))  # noqa: E731
                                  if along else math.hypot(cs[i_][0] - cs[j_][0], cs[i_][1] - cs[j_][1]))
            k = min(k, len(cs) - 1)
            return max([abs(zp[cs[i_][0]][cs[i_][1]] - zp[cs[i_ + k][0]][cs[i_ + k][1]]) / max(1e-6, PATH_CELL * run(i_, i_ + k))
                        for i_ in range(len(cs) - k)] + [0.0]) if zp is not None else 0.0

        out, i = [walk[0]], 0
        while i < len(walk) - 1:
            j = len(walk) - 1
            while j > i + 1:
                cs = cells_of(i, j)
                if all(v in own or (loose[v] and clear[v]) for v in cs) and \
                        grade(cs) <= max(PATH_CART_GRADE, grade(walk[i:j + 1], along=fr)) + 1e-9:
                    break
                j -= 1
            cs = cells_of(i, j)
            for v in cs[1:-1]:
                ux, uz = P[j][0] - P[i][0], P[j][1] - P[i][1]
                t = max(0.0, min(1.0, ((node_xy(v)[0] - P[i][0]) * ux + (node_xy(v)[1] - P[i][1]) * uz) / max(1e-9, ux * ux + uz * uz)))
                onl.setdefault(v, (P[i][0] + ux * t, P[i][1] + uz * t))
            out += cs[1:]
            if out[-1] != walk[j]:
                out.append(walk[j])
            i = j
        return out

    # (P4c look fix L2/L4) the king's road comes in square to the gate: a straight stem out of the
    # gate over the moat's water (one bridge, met head on), the approach on from its end
    base, src, edge_stem = root, None, None
    if walled_gate:
        L0 = (cm.WALLED_BERM + cm.WALLED_WIDTH + 4.0) if (plan.get("style") or {}).get("moat") else 5.0
        base = (min(size - 1.0, max(1.0, root[0] + out_dir[0] * L0)), min(size - 1.0, max(1.0, root[1] + out_dir[1] * L0)))
        src = None
    elif any(root == g_ for g_, _n in gate_axes):
        # (KR K1/K3) an unwalled keep's reserved gate: the same square stem, past the gate's 8 m and over any
        # moat or ditch round the line (one bridge, met head on)
        L0 = 8.0
        if (wet_raw is not None and rd.get("seat") is not None and (rd.get("seat") or {}).get("ditch_arc") != "old"
                and not Point(root[0] + out_dir[0] * 4.0, root[1] + out_dir[1] * 4.0).buffer(2.8).intersects(wet_raw)):
            # (PLAN_CT2 PAL review B3) a rule-2 seat's ditch stands DITCH_OUT_M farther out (castle_moat._outside_berm):
            # the stem runs on to where its way first meets the ditch, and on over it as below
            hit = LineString([root, (root[0] + out_dir[0] * 36.0, root[1] + out_dir[1] * 36.0)]).buffer(2.8).intersection(wet_raw)
            if not hit.is_empty:
                L0 = max(L0, min(40.0, math.floor(Point(root).distance(hit)) + 4.0))
        while wet_raw is not None and L0 < 40.0 and Point(root[0] + out_dir[0] * (L0 - 4.0), root[1] + out_dir[1] * (L0 - 4.0)
                                                          ).buffer(2.8).intersects(wet_raw):
            L0 += 1.0
        sq1 = Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)])
        e_ = LineString([root, (root[0] + out_dir[0] * 2 * size, root[1] + out_dir[1] * 2 * size)]).intersection(sq1)
        # (R8: a gate standing outside the 1 m inset square met it nowhere - an empty line, max() of nothing)
        e_ = max(e_.coords, key=lambda q: math.dist(q, root)) if e_.geom_type == "LineString" and not e_.is_empty else None
        if not jg and gw is None and e_ is not None and math.dist(e_, root) <= L0 + 6.0:
            L0, edge_stem = math.dist(e_, root), e_     # (a gate by the grounds' edge: the stem runs on off it)
        base = (min(size - 1.0, max(1.0, root[0] + out_dir[0] * L0)), min(size - 1.0, max(1.0, root[1] + out_dir[1] * L0)))
        src = None
    if base is not root:
        # (paths-landscape) a rule-2 gate (a walled castle's, a gatehouse built on the line): the stem runs on through
        # a forecourt before it, past the gatehouse's drums and the moat's bank - the king's road at its full width
        fc = forecourt(root, out_dir, 40.0) if (fr and (walled_gate or built_level) and not edge_stem) else None
        legs = [root, base]
        if fc is not None:
            fores.append(fc)
            legs = [root, fc[0], fc[1]] + ([base] if math.dist(root, base) > math.dist(root, fc[1]) + 0.5 else [])
            base = legs[-1]
        for p_, q_ in zip(legs, legs[1:]):
            src = {straight(p_, q_, True, fc is not None and p_ == fc[0])}
    if gmouth is not None and band_keepout is not None and any(root == g_ for g_, _n in gate_axes):
        # (gate-match; the user: "The connecting road to the castle is really wonky") a rule-2 town castle's reserved
        # gate is passed square IN as well as out: a straight stem from the gate in through the line's band until clear
        # of its keep-off, so the ward's ways leave from inside the line - the gate's open pocket let the keep's way
        # skim along the band beside the gate, out of the would-be wall line and back in (seat 2)
        band_raw = _reserved_band_geom(c, rc_curtain, [], pad=PATH_BAND_PAD_M)
        s_in = 2.0
        while s_in < 14.0 and band_raw.intersects(Point(root[0] - out_dir[0] * s_in, root[1] - out_dir[1] * s_in)):
            s_in += 0.5
        q_in = (root[0] - out_dir[0] * (s_in + 1.0), root[1] - out_dir[1] * (s_in + 1.0))
        if s_in < 14.0 and not solid_g.difference(band_keepout).contains(Point(q_in)) and \
                not unary_union(stone + lots).intersects(LineString([root, q_in])):
            straight(root, q_in, True, True)
    gw_end = None
    if gw is not None:
        # (CT-7) the town's street on from the stem's end (its nearest point on the street, a weld) to where it first
        # leaves the grounds' square, laid straight run by run on its own line (one network: the stem's end its root)
        from shapely.ops import substring
        sq1g = Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)])
        s0 = gw.project(Point(base))
        pts = [base]
        for q in (substring(gw, s0, gw.length).simplify(0.3).coords if s0 < gw.length - 0.5 else ()):
            if not sq1g.contains(Point(q)):
                x_ = LineString([pts[-1], q]).intersection(sq1g.exterior)
                x_ = [g_ for g_ in getattr(x_, "geoms", [x_]) if g_.geom_type == "Point"]
                if x_:
                    e_ = min(x_, key=lambda g_: g_.distance(Point(pts[-1])))
                    pts.append((e_.x, e_.y))
                break
            if math.dist(q, pts[-1]) > 0.3:
                pts.append(tuple(q))
        for p_, q_ in zip(pts, pts[1:]):
            straight(p_, q_, True, True)
        gw_end = pts[-1] if len(pts) >= 2 else None
    # the approach: the farthest point of the line out to the town / the road the ground lets in (a
    # joined castle's reaches the town's gate wherever the rough ground allows: L4)
    todo = []
    if not jg:          # (alone: out toward the county road's bearing - KR: the road's own, never a spur to the gate's)
        gb_ = math.radians(float(rd["road_deg"] if rd.get("road_deg") is not None else rd.get("gate_deg", 0.0)))
        far = (c + math.sin(gb_) * size, c - math.cos(gb_) * size)
        ray_ = LineString([(c, c), far]).intersection(Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)]))
        if ray_.geom_type == "LineString":      # (where the road's ray from the middle meets the edge, as W2's below)
            far = max(ray_.coords, key=lambda q: math.hypot(q[0] - c, q[1] - c))
            # (KR K2) the approach aims 3 m in from the edge, where W2 ends it ON the edge: never out to the
            # rim and a step back along it (an unwalled keep's; a walled castle's road as before)
            if not walled_gate:
                far = (far[0] + (c - far[0]) * 3.0 / max(3.0, math.dist(far, (c, c))),
                       far[1] + (c - far[1]) * 3.0 / max(3.0, math.dist(far, (c, c))))
    inside_ = lambda q: 1.0 < q[0] < size - 1.0 and 1.0 < q[1] < size - 1.0
    if jg and not inside_(jg) and inside_(far) and math.dist(far, base) > 1.0:
        # (crown fix R1) the town's street end lies past the grounds, but the site's shift (a crowned keep's
        # window) brought it inside them: the king's road runs on past it, off the grounds' edge, as unshifted
        far = (base[0] + (far[0] - base[0]) * 4.0 * size / math.dist(far, base),
               base[1] + (far[1] - base[1]) * 4.0 * size / math.dist(far, base))
    if "c" not in _OFF and walled_gate and jg and wet_raw is not None and wet_raw.buffer(2.8).contains(Point(far)):
        # (bugs-1124 L2) the town's gate fell in the moat's water (planned before the moat): the road runs on past the
        # bank in the stem's own line, never back across the water to a point in it
        far = (base[0] + out_dir[0] * size, base[1] + out_dir[1] * size)
    fl = LineString([base, far]).intersection(Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)]))
    if not fl.is_empty and fl.geom_type == "LineString":      # (the line kept to the grounds' square)
        far = max(fl.coords, key=lambda q: math.hypot(q[0] - base[0], q[1] - base[1]))
    t6 = (1.0, 0.85, 0.7, 0.55, 0.4, 0.3)
    for grid, ts in (() if (edge_stem or gw is not None) else [(loose, t6)] if jg else [(strict, t6[:4]), (loose, t6)]):
        for t in ts:
            q = (base[0] + (far[0] - base[0]) * t, base[1] + (far[1] - base[1]) * t)
            if 0 <= q[0] < size and 0 <= q[1] < size and grid[cell(q)] and cell(q) not in tree:
                todo.append(("approach", q, True, True, src))
                break
        if todo:
            break
    # (W2) the king's road runs on to where the real road meets the grounds: the town's gate (joined),
    # else the grounds' edge at the bearing of the road it joins (the approach above may stop where the
    # buildable ground does); it is routed last, so the ward's paths are laid as before
    app, out_q = next((q for nm, q, *_r in todo if nm == "approach"), base), far     # (no approach: from the gate)
    if not jg:
        rb_ = math.radians(float(rd["road_deg"] if rd.get("road_deg") is not None else rd.get("gate_deg", 0.0)))
        ray = LineString([(c, c), (c + math.sin(rb_) * 2 * size, c - math.cos(rb_) * 2 * size)]).intersection(
            Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)]))
        out_q = max(ray.coords, key=lambda q: math.hypot(q[0] - c, q[1] - c)) if ray.geom_type == "LineString" else far
    if edge_stem:       # (the stem itself leaves the grounds)
        app = out_q = base
    if gw is not None:  # (CT-7: no W2 - the town's street is the road out; its end is the road's outer end)
        app, out_q = None, (gw_end or base)
    out_in =(out_q[0] + (c - out_q[0]) * 3.0 / max(3.0, math.hypot(c - out_q[0], c - out_q[1])),
              out_q[1] + (c - out_q[1]) * 3.0 / max(3.0, math.hypot(c - out_q[0], c - out_q[1])))
    # the keep: inside a curtain the ward's own path (L2: the king's road stopped at the gate); an
    # unwalled keep's door over its own moat on a straight bridge from a knee clear of the water
    knee = None
    if wet_full is not None and not walled_gate and not moat_out and (
        band_keepout is None or LineString([keep_end, (keep_end[0], keep_end[1] - 30)]).intersects(wet_raw)
    ):
        t_ = 0.0
        while t_ < 40.0 and Point(keep_end[0], keep_end[1] - t_).buffer(2.0).intersects(wet_full):
            t_ += 1.0
        knee = (keep_end[0], max(1.0, keep_end[1] - t_ - 1.5))
        if band_keepout is not None and LineString([keep_end, knee]).intersects(band_keepout):
            best_k = None
            for k_ in range(2, 80):
                qk = (keep_end[0], max(1.0, keep_end[1] - 0.5 * k_))
                if band_tight is not None and LineString([keep_end, qk]).intersects(band_tight):
                    break
                if not Point(qk).buffer(1.2).intersects(wet_raw):
                    best_k = qk
            if best_k is not None:
                knee = best_k
                tight[cell(knee)] = True
    fore_k = None
    if fr and not walled_gate and not built_level and knee is None:
        # (paths-landscape) an unwalled keep's king's road runs on at its full width to the door, into a forecourt there
        fore_k = forecourt(keep_end, (0.0, -1.0), 3.0)
        if fore_k is not None:
            fores.append(fore_k)
    todo += [("keep", (fore_k[1] if fore_k else knee or keep_end), True, not walled_gate, None)]
    todo += sorted(((d[0], d[1], False, False, None) for d in doors), key=lambda e: math.hypot(e[1][0] - root[0], e[1][1] - root[1]))
    # (KR) the king's road runs in the open: KING_CLEAR_M off any stone or building (the house as served too)
    # but at its own ends - the gate, its stem's end, the keep's door - so a shortest way never runs along a
    # wall, nor round the far side of a house because a lot stood on the near one (_site_lots keeps off it)
    # (where the ground leaves no such room - a narrow ward between the house and its line - the way
    # nearest the middle: a step costs more the nearer it runs to a wall)
    kst = [g for g in cm.massing_parts(keep_lot, [m for m in (moat_massing or massing) if m.get("kind") != "gate"])]
    near_k = shapely.distance(unary_union(stone + kst + [_lot_poly(b) for b in buildings if b["name"] != "Keep"
                                                         and b.get("shape") == "rect"]), shapely.points(X, Z))
    rim_ = np.minimum(np.minimum(X, Z), np.minimum(size - X, size - Z)) < 3.5     # (nor along the grounds' edge
    for q_ in [root, base, out_in] + [q for nm, q, *_r in todo if nm == "approach"]:   # but where it leaves them)
        rim_ &= ((X - q_[0]) ** 2 + (Z - q_[1]) ** 2) > 6.0 ** 2
    near_k[rim_] = 0.0
    for q_, r_ in [(root, 6.0), (base, 6.0), (keep_end, 3.0)] + ([(knee, 3.0)] if knee else []) + [
            (g_, 8.0) for g_, _n in gate_axes] + [((b["x"], b["z"]), 8.0) for b in buildings if b.get("shape") == "gate"]:
        near_k[((X - q_[0]) ** 2 + (Z - q_[1]) ** 2) <= r_ ** 2] = KING_CLEAR_M
    clear = near_k >= KING_CLEAR_M
    pen_k = (1.0 + 6.0 * np.clip(1.0 - near_k / KING_CLEAR_M, 0.0, 1.0)).tolist()

    def kroute(grids, rc, src):
        """(KR) a king's road: in the clear if it can be, else the way that keeps off the walls most. (paths-landscape)
        Rule 2's off the buildable ground too where it must (at its cost): a hillside it swings across to ease its climb."""
        grids = grids[-1:] if fr else grids
        for g_ in grids:
            w_ = route(g_ & clear, rc, src)
            if w_:
                return w_
        for g_ in grids:
            w_ = route(g_, rc, src, pen_k)
            if w_:
                return w_
        return None
    keep_in = None
    for nm, q, main, king, src in todo:
        rc = cell(q)
        dry = not main or (nm == "keep" and knee is not None)     # (the knee's way in never wades the moat)
        walk = (kroute((strict_b, loose_b) if dry else (strict, loose), rc, None if dry else src) if king else None) or (
            (route(strict_b, rc) or route(loose_b, rc)) if dry else None) or (
            (route(strict, rc, src) or route(loose, rc, src)) if main else None)
        walk = walk or route(tight_main if main else tight, rc)
        if walk is None and band_hard is not None and nm == "keep":
            # (S5: a house filling its reserved line: its door's way runs along inside the line to the
            # gate, up to the band's inner edge - never across the line but at a gate)
            walk = route(open_mask(unary_union(main_parts)), rc)
        if walk is None and band_hard is not None and nm == "keep" and rc_curtain.get("outlines"):
            # (a door boxed in by the house, the line and its drums: the king's way in still runs in
            # through the gate, so the outbuildings' paths have a road inside the line to leave from)
            ward_ = Polygon([(c + float(x), c + float(z)) for x, z in rc_curtain["outlines"][0]]).buffer(0)
            for (gx, gz), (nx, nz) in _reserved_gates(c, rc_curtain, rd.get("gate_deg") or 0.0):
                s_ = 1.0 if ward_.contains(Point(gx + nx * 8.0, gz + nz * 8.0)) else -1.0
                q2 = (gx + s_ * nx * 8.0, gz + s_ * nz * 8.0)
                walk = route(strict, cell(q2)) or route(loose, cell(q2)) or route(tight_main, cell(q2))
                if walk is not None:
                    q, rc = q2, cell(q2)
                    break
        if walk is None:        # a lane too narrow for the grid: a straight spur to the nearest road it can reach
            for nb in sorted(tree, key=lambda v: math.hypot(node_xy(v)[0] - q[0], node_xy(v)[1] - q[1]))[:40]:
                if not lane_g.intersects(LineString([q, node_xy(nb)])):
                    walk = [rc, nb]
                    break
        if walk is None:
            continue                # walled in by stone: left unreached (counted by the probe)
        if nm == "approach":
            walk = pull(walk)
        exact[rc] = q
        keep_in = rc if nm == "keep" else keep_in
        tree.update(walk)
        for a, b in zip(walk, walk[1:]):
            e = (min(a, b), max(a, b))
            edges.add(e)
            if king:
                kings.add(e)
        if nm == "keep" and knee is not None and q == knee:
            straight(knee, keep_end, True)
        if nm == "keep" and fore_k is not None and q == fore_k[1]:
            straight(fore_k[1], fore_k[0], True, True)
            straight(fore_k[0], keep_end, True, True)
    out_cell, w2 = (cell(gw_end) if gw_end is not None else None), []
    if app is not None and math.hypot(out_q[0] - app[0], out_q[1] - app[1]) > 0.5:
        # (W2, last: the ward's paths as before) from the approach's end (else the tree) on to the
        # edge; the edge's own cell is the grid's border, so a cell 3 m in, and else the cell of the
        # grounds' rim that the road can reach nearest the real road's
        src_ = {cell(app)} if cell(app) in tree else None
        out_cell = cell(out_in)
        walk = kroute((strict, loose), out_cell, src_)
        walk = pull(walk) if walk else walk
        if walk is None:
            dist_, par_ = route(loose, None, src_)
            rim = [e for e in [(i, j) for i in range(1, n - 1) for j in (1, n - 2)] + [(i, j) for i in (1, n - 2) for j in range(2, n - 2)]
                   if np.isfinite(dist_[e]) and dist_[e] > 0.0]
            if rim:
                out_cell = min(rim, key=lambda e: math.hypot(node_xy(e)[0] - out_q[0], node_xy(e)[1] - out_q[1]))
                walk = [out_cell]
                while walk[-1] in par_:
                    walk.append(par_[walk[-1]])
                x_, z_ = node_xy(out_cell)
                out_q = (1.0 if out_cell[1] == 1 else size - 1.0 if out_cell[1] == n - 2 else x_,
                         1.0 if out_cell[0] == 1 else size - 1.0 if out_cell[0] == n - 2 else z_)
        if probe:       # (KR: the probe's king's road runs on to the edge too, for the lots to keep off)
            w2 = walk or []
        elif not walk:       # (a gatehouse built at the grounds' edge: straight out through its passage)
            sq_ = Polygon([(1, 1), (size - 1, 1), (size - 1, size - 1), (1, size - 1)])
            ln_ = LineString([root, (root[0] + out_dir[0] * 2 * size, root[1] + out_dir[1] * 2 * size)]).intersection(sq_)
            if ln_.geom_type == "LineString" and not ln_.intersects(unary_union(stone)):
                straight(root, ln_.coords[-1], True)
        elif walk:
            exact[out_cell] = out_q
            tree.update(walk)
            for a, b in zip(walk, walk[1:]):
                edges.add((min(a, b), max(a, b)))
                kings.add((min(a, b), max(a, b)))
    if probe:       # (Q1) the field a door's lane walks: the lanes' ground, the tree it leaves from
        tm = np.zeros((n, n), dtype=bool)
        for v in tree:
            tm[v] = True
        return {"X": X, "Z": Z, "cell": cell, "lane": tight.copy(), "tree": tm, "root": root, "keep": keep_in,
                "later": bool(built_level), "water": wet_raw,
                "king": [(node_xy(a), node_xy(b)) for a, b in sorted(kings) + list(zip(w2, w2[1:]))] + fore_strips(),
                "band": shapely.contains_xy(band_hard, X, Z) if band_hard is not None else None}
    # (S3) the ward's paths close into a loop round the keep: the shortest clear gap (<= LOOP_GAP_M)
    # between two branch ends whose way round through the tree goes round the house
    adj0 = {}
    for a, b in edges:
        adj0.setdefault(a, []).append(b)
        adj0.setdefault(b, []).append(a)
    ap = next((cell(q) for nm, q, *_r in todo if nm == "approach"), None)
    leaves = sorted(v for v, nb in adj0.items() if (len(nb) == 1 or v in exact) and v not in (r0, ap, out_cell))
    kc, loop = Point(float(keep_lot["x"]), float(keep_lot["z"])), None
    for i, a in enumerate(leaves):
        for b in leaves[i + 1:]:
            pa, pb = exact.get(a, node_xy(a)), exact.get(b, node_xy(b))
            d = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
            if not (3.0 <= d <= LOOP_GAP_M) or (loop is not None and d >= loop[0]) or lane_g.intersects(LineString([pa, pb])) \
                    or not bp.contains(LineString([pa, pb])):
                continue
            par_, todo_ = {a: None}, [a]
            while todo_ and b not in par_:
                v = todo_.pop(0)
                for w in adj0[v]:
                    if w not in par_:
                        par_[w] = v
                        todo_.append(w)
            path, v = [], b
            while v is not None and v in par_:
                path.append(exact.get(v, node_xy(v)))
                v = par_[v]
            if len(path) >= 3 and Polygon(path).buffer(0).contains(kc):
                loop = (d, pa, pb)
    if loop is not None:
        straight(loop[1], loop[2], False)
    if not walled_gate and gate_axes and kings and not (fr and not built_level):     # (paths-landscape: to the door)
        # (KR, 11-16) an unwalled keep's king's road ENDS AT THE RESERVED GATE in its line, as a walled
        # castle's at its gatehouse (L2) - and at the gatehouse built there later: the way on through the
        # ward to the door (5-8 m between house and line, no room for a 5.4 m road) is a ward track. Only
        # its type: the same cells, so every door is reached as before (and the lots, laid from the probe's,
        # stand as before); a knee's own bridge over the keep's moat stays the king's road's (a track stops
        # at the bank: any piece over water stays, with its landings). The road kept: from its outer end
        # (the grounds' edge, the town's gate) to the gate.
        kadj = {}
        for a, b in kings:
            kadj.setdefault(a, []).append(b)
            kadj.setdefault(b, []).append(a)
        gd = {v: min(math.dist(node_xy(v), g_) for g_, _n in gate_axes) for v in kadj}
        gc = min(kadj, key=lambda v: (gd[v], v))
        oe = min((v for v, nb in kadj.items() if len(nb) == 1), key=lambda v: (math.dist(node_xy(v), out_q), v), default=gc)
        if gd[gc] <= PATH_POCKET and oe != gc:
            outer, todo_ = {oe}, [oe]
            while todo_:
                v = todo_.pop()
                for w in (kadj[v] if v != gc else ()):      # (never on past the gate)
                    if w not in outer:
                        outer.add(w)
                        todo_.append(w)
            # (a bridge in the ward - the knee's to the door, any over the keep's own moat - and its landings)
            kb = unary_union(([LineString([knee, keep_end]).buffer(0.75 * PATH_CELL)] if knee is not None else [])
                             + ([wet_raw] if wet_raw is not None else []))     # (the water itself: not its 2.8 m bank)
            if gc in outer:
                kings = {e for e in kings if (e[0] in outer and e[1] in outer) or (
                    not kb.is_empty and kb.intersects(LineString([node_xy(e[0]), node_xy(e[1])])))}
                kv = {v for e in kings for v in e}
                for v in {v for e in edges - kings for v in e} & kv:      # (stops: where a road meets a track)
                    exact.setdefault(v, passage.get(v, node_xy(v)))
    if not edges:
        return None
    adj = {}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    stops = {v for v, nb in adj.items() if len(nb) != 2 or v in exact}
    roads, seen = [], set()
    for s in stops:
        for nb in adj[s]:
            if (min(s, nb), max(s, nb)) in seen:
                continue
            chain, prev, cur = [s], s, nb
            seen.add((min(s, nb), max(s, nb)))
            chain.append(cur)
            while cur not in stops:
                nxt = [v for v in adj[cur] if v != prev][0]
                seen.add((min(cur, nxt), max(cur, nxt)))
                prev, cur = cur, nxt
                chain.append(cur)
            pts = [exact.get(v, passage.get(v, onl.get(v, node_xy(v)))) for v in chain]    # (Q2: on the gate's axis)
            line = LineString(pts).simplify(0.4, preserve_topology=False)
            kind = "kings_road" if (min(s, nb), max(s, nb)) in kings else "track"
            for (x1, z1), (x2, z2) in zip(line.coords, list(line.coords)[1:]):
                if math.hypot(x2 - x1, z2 - z1) > 0.05:
                    roads.append({"x1": round(x1, 3), "z1": round(z1, 3), "x2": round(x2, 3), "z2": round(z2, 3), "type": kind})
    for a, b, hw in fores:      # (paths-landscape) the forecourt: its axis graded across its width (castle_site), its strips paved
        ax_ = LineString([a, b]).buffer(0.6)
        for r in roads:
            if r["type"] == "kings_road" and ax_.contains(LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])])):
                r["bed"] = hw
    roads += [{"x1": round(p_[0], 3), "z1": round(p_[1], 3), "x2": round(q_[0], 3), "z2": round(q_[1], 3), "type": "kings_road",
               "apron": 1} for p_, q_ in fore_strips()]
    return roads or None


# --- (P4c look fix L1) the outbuildings of a castle on its ground ------------------------------
LOT_NEAR_GATE = ("Stables", "Kennels", "Barracks", "Smithy")      # these stand toward the gate
LOT_MAY_LEAVE = ("Kennels", "Storehouse", "Kitchen Garden")      # the least: may stand outside, by the gate
LOT_BY_GATE = 36.0       # a lot outside stands within this of the gate (its centre)
LOT_RING_REACH = 24.0   # a castle with no ward line (a ring house) keeps its lots this near its stone
LOT_LOW_REACH_M = 20.0  # (FIT-1a fix) a crowned keep's lot with no spot by its line may stand up to this farther out, lower


LOT_MAX_FALL_M = 2.5      # (PLAN_T R3) a lot's footprint may fall at most this (natural max - min) under it
GARDEN_MAX_FALL_M = 4.0   # (AT1) a garden is not benched: it may fall more
LOT_STEP_M = 0.3          # (AM2) a door stand meets a bench it touches within this of its level
LOT_MOUND_M = 1.0         # (CT-G) a rule-2 well stands within this of the ground round it (to LOT_MOUND_REACH_M)
LOT_MOUND_REACH_M = 9.0
LOT_WIDE_APRON_M = 3.0    # (lots-spread) a widened lot keeps this off an unwalled keep's moat or ditch (past its own 1.5 m)
LOT_WIDE_TRIES = 40       # (lots-spread) reach tests a widened lot makes, nearest the gate first, before it is dropped
# (PLAN_CT2 D1, af85b325: "Doesn't look like the best location for a door, it opens right onto a house") a rule-2
# castle's keep door keeps its approach: no lot within a corridor this wide, straight out from its sill this far
DOOR_APPROACH_W = 6.0
DOOR_APPROACH_M = 12.0


def _natural_of(plan, size, ground=None):
    """(T3, AT2) The castle's natural ground (metres, the grounds grid) for the fall checks and the
    paths' grades: the caller's, else (a castle standing apart) its own site's from plan["site"]'s
    setting; None for a joined castle with none given, an old plan, or a size the grid does not match."""
    import numpy as np
    S = int(round(float(size)))
    if ground is None:
        st = (plan or {}).get("site") or {}
        if not isinstance(st.get("setting"), dict) or st.get("joint"):
            return None
        from db import castle_site as cs
        got = cs.natural_ground(st.get("fort_id") or "", st["setting"], plan, S)
        ground = got[0] if got else None
    g = None if ground is None else np.asarray(ground, dtype=np.float64)
    return g if (g is not None and g.shape == (S, S)) else None


def _with_ring(lay, plan, nat, massing=None):
    """(fix round S3, PLAN_T AT4) `lay` with its wet ring's natural ground recorded (castle_moat.ring_ground,
    as generate_on_demand stamps the layout it writes), so the moat the lots and paths keep off is the one
    served: a ring falling past MOAT_LINE_FALL_M is the dry ditch here too (it was the closed wet ring until
    the serve). Unchanged without the natural ground (an old plan's)."""
    if nat is not None:
        from db import castle_moat as cm
        try:
            rec = cm.ring_ground(lay, plan, nat, massing)
        except Exception as exc:
            print(f"[castle_grounds] no moat ring record ({type(exc).__name__}: {exc})")
            rec = None
        if rec:
            lay["terrace"] = {**(lay.get("terrace") or {}), "moat_ring": rec}
    return lay


def _bench_of(nat, geom):
    """(T3) A bench's level (median natural ground under geom) and its fall (max - min), as castle_site.bench
    reads them (cells centred at x = column, z = row; a small drum its nearest), on a window round geom."""
    import numpy as np
    import shapely
    n = nat.shape[0]
    x0, z0, x1, z1 = geom.bounds
    j0, i0 = max(0, int(math.floor(x0)) - 1), max(0, int(math.floor(z0)) - 1)
    j1, i1 = min(n - 1, int(math.ceil(x1)) + 1), min(n - 1, int(math.ceil(z1)) + 1)
    if j1 < j0 or i1 < i0:
        return None, 0.0
    J, I = np.meshgrid(np.arange(j0, j1 + 1, dtype=float), np.arange(i0, i1 + 1, dtype=float))
    m = shapely.contains_xy(geom, J, I)
    if not m.any():
        m = shapely.contains_xy(geom.buffer(0.75), J, I)
    if not m.any():
        return None, 0.0
    v = nat[i0:i1 + 1, j0:j1 + 1][m]
    return float(np.median(v)), float(np.ptp(v))


def _house_geom(keep_lot, massing):
    """The house's own stone in the layout frame: its keep and ranges, and any tower standing
    clear of the curtain's runs or too big for a drum (a tower keep); the Keep lot's rect only when it has no massing."""
    from shapely.ops import unary_union

    from db import castle_moat as cm

    runs = unary_union([s for s in (cm._run_shape(a, b, T) for a, b, T, _h in
                                    cm.wall_runs([m for m in massing if m.get("kind") == "wall"])) if s is not None])
    parts = [cm._block_shape(m) for m in massing if m.get("kind") in ("keep", "range")
             or (m.get("kind") == "tower" and (runs.is_empty or cm._block_shape(m).area > 120.0     # (a tower keep, even one
                                               or not cm._block_shape(m).intersects(runs.buffer(0.5))))]  # the wall meets)
    parts = [cm._to_layout(s, keep_lot) for s in parts if s is not None and not s.is_empty]
    return unary_union(parts) if parts else cm._lot_rect(keep_lot)


def _site_lots(size, c, plan, lots, keep_lot, massing, rc, poi_name, moat_massing=None, reach=None, nat=None, door=None):
    """(P4c look fix L1) A castle on its ground: its outbuildings stand IN ITS WARD (inside the
    curtain; an unwalled keep's inside its would-be curtain, on its terrace), backs to the wall and
    doors to the court, on the dry level ground (the reading's buildable: never water, a bank or a
    cliff), clear of the stone, the house, the gate's way in and each other. Where the ward has no
    room the least (LOT_MAY_LEAVE) stand just outside by the gate on dry level ground; anything
    else is dropped (printed). Pure, no rng. The placed lots, or None (the template's stand).
    `reach` (Q1): _site_roads' probe fields, as laid and with the curtain built later on the reserved
    line - a spot is taken only where, with it standing, the gate's road still reaches the keep's way in,
    every door placed before it and its own door in every one; else the next spot (a walled castle's
    lot with no such spot in its ward stands by the gate rather than being lost).
    `nat` (PLAN_T T3, R3/AM2/AM3): the natural ground; a spot is taken only where the footprint's fall is
    within LOT_MAX_FALL_M (a garden GARDEN_MAX_FALL_M) and where its door stand and a bench it touches
    (the house, a gatehouse, a drum, a lot placed before; or a lot's own lock by an earlier door) stand
    within LOT_STEP_M of one level."""
    import numpy as np
    import shapely
    from scipy import ndimage
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import nearest_points, unary_union

    from db import castle_moat as cm

    rd, sh = plan["site"]["reading"], plan["site"].get("shift") or [0.0, 0.0]
    ground = affinity.translate(Polygon(rd["buildable"][0], rd["buildable"][1:]).buffer(0), sh[0], sh[1])
    if rd.get("lot_ground"):
        # (FIT-1a fix) a crowned keep's outbuildings may stand lower (castle_site's lot_ground: the centre's buildable
        # ground and the gentle slopes joined to the crown), each still held to its fall and its door's path below
        ground = unary_union([ground] + [affinity.translate(Polygon(q[0], q[1:]).buffer(0), sh[0], sh[1]) for q in rd["lot_ground"]])
    ground = ground.intersection(box(2.5, 2.5, size - 2.5, size - 2.5))
    stone = cm.massing_parts(keep_lot, massing)
    house = _house_geom(keep_lot, massing)
    house = unary_union([house] + [s for s in stone if s.intersects(house.buffer(0.5))])
    house = cm._enclosure([house]) or house
    walled = bool(plan.get("curtain")) and any(m.get("kind") == "wall" for m in massing)
    if walled:
        ward = cm._enclosure(stone)
    elif isinstance(rc, dict) and rc.get("outlines"):
        ward = Polygon([(c + float(x), c + float(z)) for x, z in rc["outlines"][0]]).buffer(0)
        band = _reserved_band_geom(c, rc, [], pad=0.0)
        stone += [band] if band is not None else []
    else:
        ward = house.buffer(LOT_RING_REACH, join_style=2)
    ward = max(getattr(ward, "geoms", [ward]), key=lambda q: q.area) if ward is not None and not ward.is_empty else None
    if ward is None or ward.geom_type != "Polygon":
        return None
    # (S3) the AT4 record on the mini layout: a ring falling past MOAT_LINE_FALL_M is the dry ditch here as served
    mini = _with_ring({"buildings": [keep_lot], "size": size, "roads": [], **({"reserved_curtain": rc} if rc else {})},
                      plan, nat, moat_massing or massing)
    ring = cm.moat_ring(mini, plan, moat_massing or massing)
    # (an unwalled keep's own moat round the house; a curtain's is outside the ward, kept off below)
    wet = ring[1].buffer(ring[2] + ring[3] + 1.5) if (ring is not None and ring[0] == "keep") else None
    if wet is None and not walled and (plan.get("style") or {}).get("moat"):
        try:
            dm, _ = cm.build_moat(mini, plan, moat_massing or massing)
            wet = cm.water_shape(dm).buffer(1.5) if dm is not None else None
        except Exception:
            wet = None
    ent = plan.get("entrance") or {}
    g = (c + float(ent.get("x", 0.0)), c + float(ent.get("y", 0.0)))
    gb = math.radians(float(rd.get("gate_deg") or 0.0))
    way = [Point(g).buffer(6.0), LineString([g, (g[0] + math.sin(gb) * size, g[1] - math.cos(gb) * size)]).buffer(3.5)]
    if walled:          # the way in: the gate passage to the house's nearest face; the way out square to the wall
        q = nearest_points(house, Point(g))[0]
        way.append(LineString([g, (q.x, q.y)]).buffer(3.5))
        e = ward.exterior.interpolate(ward.exterior.project(Point(g)))
        dd = math.hypot(g[0] - e.x, g[1] - e.y)
        if dd > 0.3:
            u_ = ((g[0] - e.x) / dd, (g[1] - e.y) / dd) if not ward.contains(Point(g)) else ((e.x - g[0]) / dd, (e.y - g[1]) / dd)
            way.append(LineString([g, (g[0] + u_[0] * 30.0, g[1] + u_[1] * 30.0)]).buffer(4.0))
    else:               # the keep's own door, straight out over its moat
        way.append(LineString([g, (g[0], g[1] - 18.0)]).buffer(3.5))
        way.append(LineString([(g[0], g[1] - 18.0), (c + math.sin(gb) * 0.47 * size, c - math.cos(gb) * 0.47 * size)]).buffer(4.0))
        for (gx, gz), (nx, nz) in _reserved_gates(c, rc, rd.get("gate_deg") or 0.0):
            way.append(Point(gx, gz).buffer(PATH_POCKET))
            way.append(LineString([(gx - nx * 10.0, gz - nz * 10.0), (gx + nx * 12.0, gz + nz * 12.0)]).buffer(3.5))
    # (KR) nor on the king's road the gate's probe laid (as laid and built later), nor within its clearance:
    # a lot standing on it sent the road the long way round the house or the grounds' edge
    kway = [LineString(e) for fd in (reach or ()) if fd is not None for e in fd.get("king") or ()]
    # (a door's stand too: a lot facing the road keeps its stand off the road's cut, so its door meets its own ground)
    way += [unary_union(kway).buffer(KING_CLEAR_M + DOOR_STAND)] if kway else []
    if door is not None and plan["site"].get("floor_rule"):
        # (D1) the keep's door (keep_exterior_door: it faces -z) keeps its approach clear of every lot; rule 2 only
        dx_, dz_ = c + float(door[0]), c + float(door[1])
        way.append(LineString([(dx_, dz_), (dx_, dz_ - DOOR_APPROACH_M)]).buffer(DOOR_APPROACH_W / 2.0, cap_style=2))
    blocked = unary_union([s.buffer(1.5) for s in stone] + [house.buffer(1.5)] + way + ([wet] if wet is not None else []))
    hard = unary_union([s.buffer(0.8) for s in stone] + [house.buffer(0.8)] + ([wet] if wet is not None else []))   # (a door stand is open ground)
    # (PLAN_T AM3: the ward keeps its real ground now - no terrace levels it - so a lot in it keeps to the
    # reading's buildable ground too, as one outside always did)
    holes = unary_union([affinity.translate(Polygon(h), sh[0], sh[1]) for h in rd["buildable"][1:] if len(h) >= 3])
    if rd.get("lot_ground"):        # (FIT-1a fix: the holes of both grounds together)
        holes = unary_union([Polygon(r) for q in getattr(ground, "geoms", [ground]) if q.geom_type == "Polygon"
                             for r in q.interiors])
    inside = ward.intersection(box(2.5, 2.5, size - 2.5, size - 2.5)).difference(blocked).difference(holes)
    # (each spot is held to `ground` below, not the ward cut to it: a ward with room whose ground forbids
    # a lot sends it by the gate (Q3) rather than losing it. A joined castle's ward on its line keeps the old
    # exemption: its reading's buildable is a stub of the site's own ground, not the town's it stands on -
    # 40 more lots lost on the fixtures - and `nat`, the town's ground, holds its falls)
    # (PLAN_CT CT-7, D5) a castle read on its town's ground packet: its buildable IS the town's ground - no exemption
    joined = bool((plan.get("site") or {}).get("joint")) and not isinstance((plan.get("site") or {}).get("ground"), dict)
    in_ground = None if (joined and (walled or (isinstance(rc, dict) and rc.get("outlines")))) else ground
    benches = []        # (T3) (lock, level, door stand or None) of each bench a lot's door may meet
    nat0 = nat
    if nat is not None:
        from db import castle_site as cs
        if plan["site"].get("floor_rule") and "reject" in (rd.get("seat") or {}) and rd["seat"]["reject"] is None:
            # (CT-G) a QUALIFIED rule-2 seat's ward stands on its floor (castle_site.ward_floor, as scene_ground lays it):
            # a lot's fall and its door's step are read on the court, not on the hillside the floor replaced (the ring
            # keeps natural). A fall-back seat's lots are laid as before (its floor clamps: 0e2effeb's Barracks, newly
            # level, took the Stables' spot)
            fw = cs._ward({"buildings": [keep_lot], "size": size, **({"reserved_curtain": rc} if rc else {})}, plan, massing)[0]
            nat = cs.ward_floor(nat, fw)[0].astype(np.float64) if fw is not None else nat
        for fp in cs._footprints({"buildings": [keep_lot], "size": size}, int(round(float(size))), None, moat_massing or massing)[0]:
            z_ = _bench_of(nat, fp["foot"])[0]
            if z_ is not None:
                benches.append((fp.get("lock") or fp["foot"], z_, (fp.get("feather") or [None])[0] if fp["key"] == "Keep" else None))

    state, bench_memo, reach_no = [0], {}, set()      # (perf: state counts the lots placed; a spot's answers hold until the next)
    _lot_key = lambda lot: (lot["shape"], lot["x"], lot["z"], lot["angle"], lot["w"], lot["l"])

    def bench_of(lot, wide=False, mound=False):
        """(CT-G) on the floored court first; where the floor clamps (a fall-back seat's hillside), the ground's own"""
        k_ = (_lot_key(lot), wide, mound, state[0])     # (perf: the same spot asked again in a later round, nothing placed since)
        if k_ not in bench_memo:
            got_ = bench_on(lot, wide, mound, nat)
            bench_memo[k_] = bench_on(lot, wide, mound, nat0) if (got_ is None and nat0 is not nat) else got_
        return bench_memo[k_]

    def bench_on(lot, wide, mound, nat):
        """(T3) the lot's bench (lock, level, door stand), or None where its ground forbids it. `wide`: its door
        stand keeps the other bench's apron plus their level's difference off (a bench far below blends down
        over more than its apron: 45df4747's Barracks door stepped 0.51 m), where a spot allows it. `mound` (CT-G,
        a rule-2 well before its last resort; the user: "Why is the well still on such a high mound?"): its level
        within LOT_MOUND_M of the ground round it (past its apron, to LOT_MOUND_REACH_M), never on a knoll or in a pit."""
        if nat is None:
            return ()
        foot = _lot_poly(lot)
        z_, fall = _bench_of(nat, foot)
        if z_ is None or fall > (GARDEN_MAX_FALL_M if lot["shape"] == "garden" else LOT_MAX_FALL_M):
            return None
        if mound and lot["shape"] == "well" and plan["site"].get("floor_rule"):
            zr = _bench_of(nat, foot.buffer(LOT_MOUND_REACH_M).difference(foot.buffer(cs.BENCH_APRON_M)))[0]
            if zr is not None and abs(z_ - zr) > LOT_MOUND_M:
                return None
        if lot["shape"] == "garden":
            return ()       # (not benched)
        st_ = None
        if lot["shape"] == "rect":
            t_ = math.radians(float(lot["angle"]))
            u_, hl_ = (math.sin(t_), -math.cos(t_)), float(lot["l"]) / 2.0
            st_ = LineString([(lot["x"] + u_[0] * hl_, lot["z"] + u_[1] * hl_),
                              (lot["x"] + u_[0] * (hl_ + DOOR_STAND), lot["z"] + u_[1] * (hl_ + DOOR_STAND))]).buffer(1.0)
        lock_ = unary_union([foot, st_]) if st_ is not None else foot
        ap = cs.BENCH_APRON_M
        for lk, zk, sk in benches:
            if abs(zk - z_) > LOT_STEP_M and ((st_ is not None and st_.distance(lk) <= ap + (abs(zk - z_) if wide else 0.0)) or
                                              (sk is not None and sk.distance(lock_) <= ap)):
                return None
        return (lock_, z_, st_)
    apron = cm.WALLED_BERM + cm.WALLED_WIDTH + 2.0 if walled else 3.0     # (outside: off the moat's or ditch's ground)
    if walled and plan["site"].get("floor_rule") and (plan.get("style") or {}).get("moat") and rd.get("seat"):
        apron += cm.FOOT_BERM_M         # (CT-G: a seat's ditch keeps a wider berm, castle_moat._ditch)
    outside = ground.difference(unary_union([ward.buffer(apron), blocked]))
    # (ab3-fix) a rule-2 seat's last resort, for a lot the passes above leave with no spot: castle_site's lot_dry (dry,
    # rock-free, off the water, any grade), each spot still held to its fall and its door's path - lower, never lost.
    # (A joined castle's lot_dry is cut to its reserved square: its far spots stay on its own ground, never the town's)
    dry = (unary_union([affinity.translate(Polygon(q[0], q[1:]).buffer(0), sh[0], sh[1]) for q in rd["lot_dry"]])
           if rd.get("lot_dry") else None)
    if dry is None and "turn_deg" in plan["site"] and not (plan["site"].get("joint") or {}).get("junctions"):
        # (keep-lots) a LONE rule-2 castle that gave its seat up (castle_plan._crown_keeps_lots' crown-off plan: no
        # lot_dry) still keeps the round, on its own ground (CT-3 marks a ground-picked plan with turn_deg; rule 1 never)
        dry = ground
    dry_out = dry.difference(unary_union([ward.buffer(apron), blocked])) if dry is not None else None
    last = () if dry is None else (
        ("in", ward.intersection(box(2.5, 2.5, size - 2.5, size - 2.5)).difference(blocked), 1, False, dry),
        ("out", dry_out, -1, False, None), ("out", dry_out, -1, True, None))
    # (lots-spread, the user 11-17: "other building can also be more spread out IF NEEDED, otherwise on flat terrain,
    # they can stay a bit closer as now"; of 4c07f1_w's garden: "Can it simply not just spawn somewhere else on the
    # map?") a LONE rule-2 castle's widening round, after every pass above and only for a lot none held: anywhere on
    # its dry ground (lot_dry) off the ditch's apron, the scarp rock (SCARP_CLEAR_M) and the water, nearest the gate
    # first, each spot still held to its fall, its door's step (a planted plot has none) and a path from the gate
    spread = None
    if dry_out is not None and not dry_out.is_empty and not (plan["site"].get("joint") or {}).get("junctions"):
        rock = cm.seat_rock(plan)
        spread = dry_out.difference(unary_union([q for q in (rock.buffer(cm.SCARP_CLEAR_M) if rock is not None else None,
                                                           wet.buffer(LOT_WIDE_APRON_M) if wet is not None else None)
                                               if q is not None]))
        spread = None if spread.is_empty else spread
    W = ward.exterior
    steps = [W.interpolate(2.0 * i) for i in range(int(W.length // 2.0) + 1)]

    def normal_at(p, sign):
        a, b = W.interpolate(max(0.0, W.project(p) - 1.0)), W.interpolate(min(W.length, W.project(p) + 1.0))
        n = (-(b.y - a.y), b.x - a.x)
        ln = math.hypot(*n) or 1.0
        n = (n[0] / ln, n[1] / ln)
        return n if ward.contains(Point(p.x + n[0], p.y + n[1])) == (sign > 0) else (-n[0], -n[1])

    # (a curtain built later whose keep the gate cannot reach - the house fills its line - judges no lot:
    # that is the line's fault, and every lot would be dropped for it; elsewhere a door reaches the gate)
    fields = [dict(fd, ok=fd["lane"] | fd["tree"], doors=[]) for fd in (reach or ())
              if fd is not None and (fd["keep"] is not None or not fd["later"])]

    _ALL8 = np.ones((3, 3), dtype=int)

    def _reaches(lot, commit=False):
        """(Q1) from the gate's road (over the bridges its main way took), the keep's way in and the lot's
        door, and every door before it, still reached in every field."""
        dp = None
        if lot["shape"] == "rect":
            t_ = math.radians(float(lot["angle"]))
            dp = (lot["x"] + math.sin(t_) * (float(lot["l"]) / 2.0 + DOOR_STAND), lot["z"] - math.cos(t_) * (float(lot["l"]) / 2.0 + DOOR_STAND))
        fence = _lot_poly(lot, 0.3)
        poly27, poly15 = _lot_poly(lot, 2.7), _lot_poly(lot, 1.5)
        fx0, fz0, fx1, fz1 = fence.bounds
        outs = []
        for fd in fields:
            X, Z, cl = fd["X"], fd["Z"], fd["cell"]
            # (perf: the fence covers only the cells inside its bounds; the rest of the grid is outside it)
            cov = np.zeros(X.shape, dtype=bool)
            j0, j1 = np.searchsorted(X[0], [fx0, fx1], "left")[0], np.searchsorted(X[0], fx1, "right")
            i0, i1 = np.searchsorted(Z[:, 0], fz0, "left"), np.searchsorted(Z[:, 0], fz1, "right")
            if j1 > j0 and i1 > i0:
                cov[i0:i1, j0:j1] = shapely.contains_xy(fence, X[i0:i1, j0:j1], Z[i0:i1, j0:j1])
            if poly27.contains(Point(fd["root"])):     # (the gate's own ground stays the root)
                return False
            if fd["later"] and fd["water"] is not None and (poly15.intersects(fd["water"]) or (
                    dp is not None and Point(dp).distance(fd["water"]) < 2.0)):  # (nor at the moat a built ring moves: its bank cuts paths)
                return False
            ok = fd["ok"] & ~cov
            ds = fd["doors"] + ([dp] if dp else [])
            for q in ds:       # (a door's own ground is open, as the router opens it; only the window the disk can reach is read)
                wj0, wj1 = np.searchsorted(X[0], q[0] - 1.7, "left"), np.searchsorted(X[0], q[0] + 1.7, "right")
                wi0, wi1 = np.searchsorted(Z[:, 0], q[1] - 1.7, "left"), np.searchsorted(Z[:, 0], q[1] + 1.7, "right")
                if wj1 > wj0 and wi1 > wi0:
                    disk = ((X[wi0:wi1, wj0:wj1] - q[0]) ** 2 + (Z[wi0:wi1, wj0:wj1] - q[1]) ** 2) <= 1.7 ** 2
                    ok[wi0:wi1, wj0:wj1] |= disk if fd["band"] is None else (disk & ~fd["band"][wi0:wi1, wj0:wj1])
                ok[cl(q)] = True
            lab, _n = ndimage.label(ok, structure=_ALL8)
            home = int(lab[cl(fd["root"])])
            if not home or (fd["keep"] is not None and int(lab[fd["keep"]]) != home) or any(int(lab[cl(q)]) != home for q in ds):
                return False
            outs.append(cov)
        if commit:
            for fd, cov in zip(fields, outs):
                fd["ok"] &= ~cov
                fd["doors"] += [dp] if dp else []
        return True

    def reaches(lot, commit=False):
        rk_ = (_lot_key(lot), state[0])
        if rk_ in reach_no:
            return False
        ok_ = _reaches(lot, commit)
        if not ok_:
            reach_no.add(rk_)
        elif commit:
            state[0] += 1
        return ok_

    def widen(b):
        """(lots-spread) the widening round's spot for lot b, or None: a 2.5 m grid over `spread` less the lots placed,
        door to the house or to the gate, the nearest the gate whose ground and path allow it (LOT_WIDE_TRIES reach
        tests at most)."""
        pu = unary_union(placed) if placed else None
        free = spread.difference(pu) if pu is not None else spread
        core = free.buffer(-min(float(b["w"]), float(b["l"])) / 2.0)
        if core.is_empty:
            return None
        x0, z0, x1, z1 = core.bounds
        X, Z = np.meshgrid(np.arange(x0, x1 + 0.01, 2.5), np.arange(z0, z1 + 0.01, 2.5))
        sel = shapely.contains_xy(core, X, Z)
        cands = []
        for qx, qz in zip(X[sel].tolist(), Z[sel].tolist()):
            h = nearest_points(house, Point(qx, qz))[0]
            for tx, tz in ((h.x, h.y), g):
                dd = math.hypot(tx - qx, tz - qz) or 1.0
                lot = dict(b, x=round(qx, 3), z=round(qz, 3),
                           angle=round(math.degrees(math.atan2((tx - qx) / dd, -(tz - qz) / dd)) % 360.0, 2))
                t_ = math.radians(lot["angle"])
                dp = Point(lot["x"] + math.sin(t_) * (float(b["l"]) / 2.0 + DOOR_STAND), lot["z"] - math.cos(t_) * (float(b["l"]) / 2.0 + DOOR_STAND))
                if free.contains(_lot_poly(lot)) and (b["shape"] != "rect" or not (hard.contains(dp) or (pu is not None and pu.contains(dp)))):
                    cands.append((round(math.hypot(qx - g[0], qz - g[1]), 3), lot["x"], lot["z"], lot["angle"], lot))
        tries = 0
        for e in sorted(cands, key=lambda e: e[:4]):
            bn = bench_of(e[4], not walled, False)      # (a garden: its fall alone, GARDEN_MAX_FALL_M)
            if bn is None:
                continue
            if reaches(e[4], commit=True):
                benches.extend([bn] if bn else [])
                return e[4]
            tries += 1
            if tries >= LOT_WIDE_TRIES:
                return None
        return None

    placed, out = [], {}
    order = sorted(range(len(lots)), key=lambda i: (lots[i]["shape"] != "rect", -float(lots[i]["w"]) * float(lots[i]["l"]), i))
    # (ab3-fix: `last` once all have stood; keep-lots: then once more, any lot outside, so none of round 1 moves;
    # lots-spread: then the widening round, 3)
    for i, rnd in [(i, 0) for i in order] + [(i, r_) for r_ in (1, 2) if last for i in order] + [(i, 3) for i in order if spread is not None]:
        if i in out:
            continue
        b = lots[i]
        got, shut = None, False
        # (FIT-1a fix) a crowned keep's lot with no spot by the castle stands farther out, down on the lower ground -
        # never a joined castle's (review B4: its lots are served on the town's ground, where that far out is town)
        for where, area, sign, far, ig in () if rnd == 3 else last if rnd else (("in", inside, 1, False, in_ground), ("out", outside, -1, False, None)) + (
                (("out", outside, -1, True, None),) if rd.get("lot_ground") and not joined else ()):
            if where == "out" and walled and b["name"] not in LOT_MAY_LEAVE and not shut and rnd < 2:
                break       # (Q3: unless the ward had room but no spot the gate reaches: then by the gate, not lost)
            # (keep-lots) the third round sends ANY lot out: a walled tower's small ward holds no barracks, chapel, smithy or
            # stables, and they stand outside the curtain by the gate (as a castle village's do), never lost; its far spots
            # are sought at quarter steps of LOT_LOW_REACH_M (a small grounds' dry strip past the ditch's apron is narrow)
            pu = unary_union(placed) if placed else None
            free = area.difference(pu) if pu is not None else area
            if free.is_empty:
                continue
            offs = (1.0, 2.5, 4.0, 6.0, 8.5) if b["shape"] != "well" else (6.0, 10.0, 14.0)
            offs = [o + (apron if where == "out" else 0.0) for o in offs]
            if far:
                offs = [o + f_ for f_ in ((LOT_LOW_REACH_M / 2.0, LOT_LOW_REACH_M) if rnd < 2 else
                                         (LOT_LOW_REACH_M / 4.0, LOT_LOW_REACH_M / 2.0, 0.75 * LOT_LOW_REACH_M, LOT_LOW_REACH_M)) for o in offs]
            elif where == "out" and any(fd["later"] and fd["water"] is not None for fd in fields):
                offs += [o + 14.0 for o in offs]     # (and past the moat a curtain built later moves out)
            cands, spots = [], []
            for p in steps:     # backs to the wall (or, outside, to the castle), doors to the court
                n = normal_at(p, sign)
                spots += [((p.x + n[0] * (o + float(b["l"]) / 2.0), p.y + n[1] * (o + float(b["l"]) / 2.0)), (n[0] * sign, n[1] * sign)) for o in offs]
            if where == "in":   # failing that, standing free in the ward, its door to the house
                x0, z0, x1, z1 = free.bounds
                for xi in range(int((x1 - x0) / 2.5) + 1):
                    for zi in range(int((z1 - z0) / 2.5) + 1):
                        q = (x0 + 2.5 * xi, z0 + 2.5 * zi)
                        h = nearest_points(house, Point(q))[0]
                        dd = math.hypot(h.x - q[0], h.y - q[1]) or 1.0
                        spots.append((q, ((h.x - q[0]) / dd, (h.y - q[1]) / dd)))
            # (perf: the cheap gate test first, then every spot's footprint against `free` in one call - the same tests)
            pre = []
            for k_, (q, n) in enumerate(spots):
                lot = dict(b, x=round(q[0], 3), z=round(q[1], 3), angle=round(math.degrees(math.atan2(n[0], -n[1])) % 360.0, 2))
                near = math.hypot(lot["x"] - g[0], lot["z"] - g[1])
                if where == "in" or not walled or near <= LOT_BY_GATE + (LOT_LOW_REACH_M if rnd and far else 0.0):
                    pre.append((k_, near, lot))
            if pre:
                shapely.prepare(free)
                fits = shapely.contains(free, np.array([_lot_poly(e[2]) for e in pre], dtype=object))
            for (k_, near, lot), fit in zip(pre, fits.tolist() if pre else ()):
                if not fit:
                    continue
                t_ = math.radians(lot["angle"])
                dp = Point(lot["x"] + math.sin(t_) * (float(b["l"]) / 2.0 + DOOR_STAND), lot["z"] - math.cos(t_) * (float(b["l"]) / 2.0 + DOOR_STAND))
                if not hard.contains(dp) and not (pu is not None and pu.contains(dp)):
                    cands.append(((k_ >= len(steps) * len(offs)), (near if (b["name"] in LOT_NEAR_GATE or where == "out") else -near), lot))
            # (Q1) the best spot whose door the gate's paths reach, as laid and once the curtain is built
            sat = False         # (T3: a spot its ground allows - its fall, its door's step - else none for Q3)
            # (an unwalled keep's lots, laid afresh by the KR round: a spot clear of the wide apron first, any after)
            for wide, e in [(w_, e) for w_ in ((False,) if walled else (True, False))
                            for e in sorted(cands, key=lambda e: (e[0], round(e[1], 3), e[2]["x"], e[2]["z"]))]:
                if got is not None:
                    break
                if where == "in" and ig is not None and not ig.contains(_lot_poly(e[2])):
                    continue
                bn = bench_of(e[2], wide, not rnd)         # (its ground first: the reach commits)
                if bn is None:
                    continue
                sat = True
                if reaches(e[2], commit=True):
                    got = e[2]
                    benches.extend([bn] if bn else [])
                    break
            if got is not None:
                break
            shut = sat
        if got is None and rnd == 3:
            got = widen(b)
        if got is None:
            if rnd == (3 if spread is not None else 2) or not last:
                print(f"[castle_grounds] {poi_name}: no room for {b['name']} in the ward or by the gate — lot dropped")
            continue
        t_ = math.radians(got["angle"])      # (its door stand too: no later lot stands on it)
        placed += [_lot_poly(got, 1.2), Point(got["x"] + math.sin(t_) * (float(got["l"]) / 2.0 + DOOR_STAND),
                                              got["z"] - math.cos(t_) * (float(got["l"]) / 2.0 + DOOR_STAND)).buffer(2.0)]
        out[i] = got
    return [out[i] for i in sorted(out)]


# --- (PLAN_CT2 T4a) the castle's scene as a READER of its town's layout ---------------------------------------------
# A rule-2 castle laid out by the town (db/town_castle: lots, ways, moat, revetments, floor in TOWN metres) has its
# scene read off that feature, never planned a second time: castle_fit.ensure stamps the feature's slice on the plan
# (`plan["site"]["town_castle"]`, castle_fit.town_stash) when the town is drawn round the house. The grounds square is
# the town's, turned by the frame's turn about the castle's centre K and moved by the plan's shift (the inverse of
# town_castle.place: grounds point = (S/2 + shift) + R(-turn)(town point - K)).
TOWN_ROUND = 3     # decimals of a grounds coordinate read off the town's (its own are 2)


def town_castle(plan):
    """The town's castle feature as the plan holds it (castle_fit.town_stash), or None: nothing laid by the town."""
    tc = (((plan or {}).get("site") or {}).get("town_castle")) if isinstance(plan, dict) else None
    return tc if isinstance(tc, dict) and tc.get("v") and isinstance(tc.get("lots"), list) else None


def _town_frame(plan, tc, size):
    """(to_grounds(town point) -> [x, z], turn_deg): the inverse of town_castle.place for this plan's square."""
    sh = ((plan or {}).get("site") or {}).get("shift") or [0.0, 0.0]
    ox, oz = float(size) / 2.0 + float(sh[0]), float(size) / 2.0 + float(sh[1])
    kx, kz = float(tc["k"][0]), float(tc["k"][1])
    t = float(tc.get("turn_deg") or 0.0)
    a = math.radians(t)
    ca, sa = math.cos(a), math.sin(a)

    def g(p):
        dx, dz = float(p[0]) - kx, float(p[1]) - kz
        return [round(ox + ca * dx + sa * dz, TOWN_ROUND), round(oz - sa * dx + ca * dz, TOWN_ROUND)]
    return g, t


def _town_terrace(tc, g):
    """layout["terrace"] as castle_site.scene_ground records it, from the town's floor record (its benches' levels,
    the ward's floor, the revetments' lines moved into the grounds' frame)."""
    fl = tc.get("floor") or {}
    rows = [dict(r) for r in fl.get("benches") or []]
    kz = next((r["z_m"] for r in rows if r.get("key") == "Keep"), None)
    ter = {"benches": rows, "source": "town"}
    if kz is not None:
        ter["z_m"] = kz
    if tc.get("revetments"):
        ter["revetments"] = [dict(r, line=[[round(v, 2) for v in g(q)] for q in r["line"]]) for r in tc["revetments"]]
    if fl.get("ward"):
        ter["ward_floor"] = dict(fl["ward"])
    return ter


def _town_moat(tc, g, layout, plan):
    """The town's LayoutMoat record in the grounds' frame (its line, bridges and leat moved, the rest as laid) with the
    gate's landing castle_moat serves, or None for a castle with no moat."""
    rec = tc.get("moat")
    if not isinstance(rec, dict) or not rec.get("line"):
        return None
    m = copy.deepcopy(rec)
    m["line"] = [g(q) for q in rec["line"]]
    m["bridges"] = [dict(b, x1=g((b["x1"], b["z1"]))[0], z1=g((b["x1"], b["z1"]))[1],
                         x2=g((b["x2"], b["z2"]))[0], z2=g((b["x2"], b["z2"]))[1]) for b in rec.get("bridges") or []]
    for q in m.get("cuts") or []:       # (an estate's causeway, town_castle._partly; a town's record has no cuts)
        o, a, b = g((q["x"], q["z"])), g((q["x"] + q["ux"], q["z"] + q["uz"])), g((q["x"] + q["vx"], q["z"] + q["vz"]))
        q.update(x=o[0], z=o[1], ux=a[0] - o[0], uz=a[1] - o[1], vx=b[0] - o[0], vz=b[1] - o[1])
    ch = rec.get("channel_to_river")
    if ch:
        m["channel_to_river"] = dict(ch, x1=g((ch["x1"], ch["z1"]))[0], z1=g((ch["x1"], ch["z1"]))[1],
                                     x2=g((ch["x2"], ch["z2"]))[0], z2=g((ch["x2"], ch["z2"]))[1])
    try:
        from shapely.geometry import LineString

        from db import castle_moat as cm
        water = (LineString(m["line"] + ([m["line"][0]] if m.get("closed", True) else [])).buffer(float(m["width"]) / 2.0)
                 if m.get("source") == "ditch" else cm.water_shape(m))
        m["landing"] = cm._landing(layout, water, plan)
    except Exception as exc:     # (the landing is a preference: the default one stands)
        print(f"[castle_grounds] no landing for the town's moat ({type(exc).__name__}: {exc})")
    return m


def town_ground(plan, tc=None):
    """(hf, terrace) the castle scene's ground as the TOWN has it: its floored heightfield (the file castle_fit.ensure
    wrote, metres) resampled into the grounds' square (bilinear, 1 m, through the frame's turn and the plan's shift).
    No second levelling (the town's floor is the castle's), no ground packet. None without a town's feature or file."""
    import numpy as np
    from scipy import ndimage

    from db import world_paths
    tc = tc or town_castle(plan)
    if tc is None or not tc.get("town_id") or not tc.get("size"):
        return None
    n = int(tc["size"])
    path = os.path.join(world_paths.tier3_dir(), f"{tc.get('hf_id') or tc['town_id']}_heightmap.bin")
    raw = np.fromfile(path, dtype=np.float32) if os.path.exists(path) else None
    if raw is None or raw.size != n * n:
        return None
    S = int(round(float(plan["grounds_size"])))
    sh = ((plan or {}).get("site") or {}).get("shift") or [0.0, 0.0]
    a = math.radians(float(tc.get("turn_deg") or 0.0))
    X, Z = np.meshgrid(np.arange(S, dtype=float), np.arange(S, dtype=float))
    dx, dz = X - (S / 2.0 + float(sh[0])), Z - (S / 2.0 + float(sh[1]))
    tx = float(tc["k"][0]) + math.cos(a) * dx - math.sin(a) * dz
    tz = float(tc["k"][1]) + math.sin(a) * dx + math.cos(a) * dz
    hf = ndimage.map_coordinates(raw.reshape(n, n), [tz, tx], order=1, mode="nearest").astype(np.float32)
    g, _t = _town_frame(plan, tc, S)
    return hf, _town_terrace(tc, g)


def _read_town_lots(tc, g, turn):
    """The town's outbuildings and ways as grounds lots and roads (castle_grounds' own shapes)."""
    lots = []
    for b in tc["lots"]:
        x, z = g((b["x"], b["z"]))
        lot = _lot(b["name"], "Castle", x, z, b["w"], b["l"], round((float(b["angle"]) - turn) % 360.0, 2), b["shape"])
        lot["where"] = b.get("where")
        lots.append(lot)
    roads = []
    for w in tc["ways"]:
        pts = [g(q) for q in w["pts"]]
        roads += [{"x1": a[0], "z1": a[1], "x2": b[0], "z2": b[1], "type": w["kind"]}
                  for a, b in zip(pts, pts[1:]) if a != b]
    return lots, roads


def build_castle_grounds_layout(
    poi_id, poi_name, px, py, plan=None, envelope=_UNSET, works_built=None, ground=None, town=True,
):
    """A rounded-square bailey: curtain wall ring with corner towers, a
    gatehouse to the south, the keep centered, and outbuildings hugging the
    walls. Front faces (-l/2 rotated by angle) open into the courtyard.
    All positions scale with the plan's tier-driven grounds size.
    `ground` (PLAN_T T3, AT2): the castle's natural ground in metres on its grounds grid
    (castle_site.natural_ground); a castle standing apart reads its own from plan["site"]'s setting,
    a joined castle's is the town's and comes only from the caller (none: no fall checks).
    `town` (PLAN_CT2 T4a): a plan carrying its town's castle feature (`plan["site"]["town_castle"]`) is READ, never
    planned (its lots, ways, moat, terrace as the town laid them); False plans as ever (the fit's own reserve, a solve)."""
    if envelope is _UNSET:
        env = (plan or {}).get("envelope") if isinstance(plan, dict) else None
    else:
        env = envelope

    if env is None:
        rng = random.Random(zlib.crc32(poi_id.encode()))
        j = lambda amt: (rng.random() - 0.5) * 2 * amt  # jitter

        size = float(plan["grounds_size"]) if plan else GROUNDS_SIZE
        keep_w = float(plan["width"]) if plan else 14.0
        keep_l = float(plan["length"]) if plan else 18.0
        k = size / 100.0  # scale factor for the classic 100x100 template
        c = size / 2.0    # center

        keep_lot = _lot("Keep", "Castle", c, c, keep_w, keep_l, 0, "rect")
        if plan and plan.get("massing"):
            keep_lot["massing"] = plan["massing"]
        if plan and plan.get("style", {}).get("tint"):
            keep_lot["tint"] = plan["style"]["tint"]
        _ent = (plan or {}).get("entrance") or {}
        try:
            keep_lot["entrance"] = [round(float(_ent["x"]), 3),
                                    round(float(_ent["y"]), 3)]
        except (KeyError, TypeError, ValueError):
            pass

        walled_plan = bool(plan and plan.get("curtain"))
        has_moat = bool(plan and plan.get("style", {}).get("moat")) and walled_plan

        buildings = [keep_lot]
        if not walled_plan:
            buildings += _template_ring(k, c)
        buildings += [
            _lot("Stables", "Castle", (30 + j(1.5)) * k, 22.5 * k, 11, 6, 180, "rect"),
            _lot("Kennels", "Castle", (40 + j(1.0)) * k, 22 * k, 5, 5, 180, "rect"),
            _lot("Barracks", "Castle", (68 + j(1.5)) * k, 23 * k, 13, 7, 180, "rect"),
            _lot("Smithy", "Castle", (22 + j(1.0)) * k, (42 + j(2.0)) * k, 8, 6, 90, "rect"),
            _lot("Chapel", "Castle", 78.5 * k, (55 + j(2.0)) * k, 7, 11, 270, "rect"),
            _lot("Storehouse", "Castle", (22 + j(1.0)) * k, (62 + j(2.0)) * k, 7, 8, 90, "rect"),
            _lot("Courtyard Well", "Castle", 44 * k, 33 * k, 3, 3, 0, "well"),
            _lot("Kitchen Garden", "Castle", (63 + j(1.5)) * k, (72 + j(1.5)) * k, 12, 9, 0, "garden"),
            _lot("Kitchen Garden", "Castle", (36 + j(1.5)) * k, (73 + j(1.5)) * k, 9, 7, 0, "garden"),
        ]

        keep_hw = keep_w / 2.0 + KEEP_CLEAR_MARGIN
        keep_hl = keep_l / 2.0 + KEEP_CLEAR_MARGIN
        movable = [b for b in buildings
                   if b["shape"] in MOVABLE_SHAPES and b["name"] != "Keep"]
        big_keep = (walled_plan
                    or any(_hits_box(b, c, c, keep_hw, keep_hl) for b in movable)
                    or max(keep_hw, keep_hl) > 0.25 * size)
        if big_keep:
            for b in movable:
                if not _hits_box(b, c, c, keep_hw, keep_hl):
                    continue
                if not _shove_outward(b, c, keep_hw, keep_hl, size):
                    print(f"[castle_grounds] {poi_name}: no room for "
                          f"{b['name']} beside a {keep_w:.0f}x{keep_l:.0f} keep "
                          f"in a {size:.0f} bailey — lot dropped")
                    buildings.remove(b)

        block_hw = keep_w / 2.0 + (MOAT_REACH if has_moat else 0.0)
        block_hl = keep_l / 2.0 + (MOAT_REACH if has_moat else 0.0)
        spine_end = c - block_hl - ROAD_GAP
        approach = []
        spine_top = spine_end
        door = keep_exterior_door(keep_lot.get("entrance"), (plan or {}).get("massing"))
        if door is not None and not (abs(door[0]) < DOOR_TOUCH
                                     and abs(door[1] + keep_l / 2.0) < DOOR_TOUCH):
            dx, dz = c + door[0], c + door[1]
            stop_z = dz - ROAD_GAP
            if has_moat:
                stop_z = min(stop_z, spine_end)
            if abs(door[0]) < DOOR_TOUCH:
                dx = c
                top = min(stop_z, spine_end)
            else:
                x_lo, x_hi = min(c, dx) - APPROACH_CLEAR, max(c, dx) + APPROACH_CLEAR
                front = [c + float(m["y1"]) for m in (plan or {}).get("massing") or []
                         if c + float(m["x1"]) < x_hi and c + float(m["x2"]) > x_lo]
                if has_moat:
                    front.append(c - keep_l / 2.0 - MOAT_REACH)
                top = min([stop_z, spine_end] + [z - APPROACH_CLEAR for z in front])
                approach.append({"x1": c, "z1": top, "x2": dx, "z2": top, "type": "kings_road"})
            if stop_z > top + DOOR_TOUCH:
                approach.append({"x1": dx, "z1": top, "x2": dx, "z2": stop_z, "type": "kings_road"})
            half = APPROACH_CLEAR - 0.8
            blocked = any(
                _hits_box(b, (min(s["x1"], s["x2"]) + max(s["x1"], s["x2"])) / 2.0,
                          (min(s["z1"], s["z2"]) + max(s["z1"], s["z2"])) / 2.0,
                          abs(s["x2"] - s["x1"]) / 2.0 + half, abs(s["z2"] - s["z1"]) / 2.0 + half)
                for s in approach for b in buildings if b["name"] not in ("Keep", "Moat"))
            if blocked:
                approach = []
            else:
                spine_top = top
        roads = [
            {"x1": c, "z1": 8 * k, "x2": c, "z2": spine_top, "type": "kings_road"},
            {"x1": c, "z1": 30 * k, "x2": 30 * k, "z2": 26 * k, "type": "track"},
            {"x1": c, "z1": 30 * k, "x2": 40 * k, "z2": 25 * k, "type": "track"},
            {"x1": c, "z1": 30 * k, "x2": 68 * k, "z2": 27 * k, "type": "track"},
            {"x1": c, "z1": min(38 * k, spine_end), "x2": 26 * k, "z2": 43 * k, "type": "track"},
            {"x1": 26 * k, "z1": 43 * k, "x2": 26 * k, "z2": 61 * k, "type": "track"},
            {"x1": c, "z1": min(35 * k, spine_end), "x2": 74 * k, "z2": 54 * k, "type": "track"},
            {"x1": 74 * k, "z1": 54 * k, "x2": 62 * k, "z2": 68 * k, "type": "track"},
        ]

        if big_keep:
            kept = []
            for seg in roads:
                clipped = _clip_road(seg, c, c, block_hw + ROAD_GAP, block_hl + ROAD_GAP)
                if clipped is None:
                    print(f"[castle_grounds] {poi_name}: a {seg['type']} ran wholly "
                          f"under the keep footprint — track dropped")
                    continue
                kept.append(clipped)
            roads = kept
        roads += approach

        return {
            "name": f"Castle_{poi_id}",
            "kind": "castle_grounds",
            "size": size,
            "elevation_type": "plains",
            "has_coast": False,
            "has_river": False,
            "seed": zlib.crc32(poi_id.encode()) % 1_000_000,
            "buildings": buildings,
            "roads": roads,
        }

    # --- Envelope-aware grounds (new worlds) --------------------------------
    from db.castle_envelope import (
        curtain_built,
        footprint as plan_footprint,
        read as read_envelope,
        walls_level,
    )
    from db.castle_grammar.curtain import RING_ARCHES

    env_d = read_envelope(env) or (dict(env) if isinstance(env, dict) else {})
    fp = plan_footprint(plan) if (isinstance(plan, dict) and "grounds_size" in plan) else None
    rng = random.Random(zlib.crc32(poi_id.encode()))
    j = lambda amt: (rng.random() - 0.5) * 2 * amt  # jitter

    size = (
        float(fp["grounds_size"])
        if fp is not None
        else float(env_d.get("grounds_size") or (plan["grounds_size"] if plan else GROUNDS_SIZE))
    )
    keep_w = float(plan["width"]) if plan else 14.0
    keep_l = float(plan["length"]) if plan else 18.0
    k = size / 100.0
    c = size / 2.0

    keep_lot = _lot("Keep", "Castle", c, c, keep_w, keep_l, 0, "rect")
    if plan and plan.get("massing"):
        keep_lot["massing"] = plan["massing"]
    if plan and plan.get("style", {}).get("tint"):
        keep_lot["tint"] = plan["style"]["tint"]
    _ent = (plan or {}).get("entrance") or {}
    try:
        keep_lot["entrance"] = [round(float(_ent["x"]), 3),
                                round(float(_ent["y"]), 3)]
    except (KeyError, TypeError, ValueError):
        pass

    ring_arch = bool(plan and plan.get("archetype") in RING_ARCHES)
    massing = (plan or {}).get("massing") or []
    plan_has_own_ring = bool(
        ring_arch
        or (plan and plan.get("curtain") and any(m.get("kind") == "wall" for m in massing))
    )
    wab = (
        bool(fp["walled_at_birth"])
        if fp is not None
        else bool(env_d.get("walled_at_birth") or ring_arch)
    )
    unwalled_at_birth = not wab
    built = bool(
        ring_arch
        or curtain_built({"envelope": env_d, "walled_at_birth": wab}, works_built)
    )

    keep_hw = keep_w / 2.0 + KEEP_CLEAR_MARGIN
    keep_hl = keep_l / 2.0 + KEEP_CLEAR_MARGIN

    rc_eff = None
    ring_lots = []
    used_fallback = False
    if unwalled_at_birth:
        rc = fp["reserved_curtain"] if fp is not None else None
        if rc is None:
            used_fallback = True
            rc_eff, ring_lots = _fallback_reserved_curtain(k, c, keep_hw, keep_hl)
        else:
            rc_eff = rc
            ring_lots = _template_ring(k, c, outline=rc)

    has_moat = bool(plan and plan.get("style", {}).get("moat")) and plan_has_own_ring
    from db.castle_moat import site_reading
    site_rd = site_reading(plan)
    if site_rd is not None:
        # (P4c D-f) on its ground the moat is wet only where the reading allows it
        has_moat = has_moat and bool(site_rd.get("moat_ok"))

    buildings = [keep_lot]
    if built and not plan_has_own_ring:
        if unwalled_at_birth:
            buildings += ring_lots
        else:
            buildings += _template_ring(k, c)
    tc = town_castle(plan) if town else None
    if tc is not None:
        # (PLAN_CT2 T4a) a castle the TOWN laid out: its scene is the town's feature in the grounds' frame - no lot
        # placed, no road routed here (_site_lots / _site_roads never run), no ground packet read
        g_, turn_ = _town_frame(plan, tc, size)
        t_lots, t_roads = _read_town_lots(tc, g_, turn_)
        out = {"name": f"Castle_{poi_id}", "kind": "castle_grounds", "size": size, "elevation_type": "plains",
               "has_coast": False, "has_river": False, "seed": zlib.crc32(poi_id.encode()) % 1_000_000,
               "buildings": buildings + t_lots, "roads": t_roads, "town_read": True}
        gr_ = ((plan or {}).get("site") or {}).get("ground")
        if isinstance(gr_, dict):
            out["turn_deg"] = round(float(gr_.get("turn_deg") or 0.0), 1)
        if site_rd is not None:
            out["has_river"] = bool(site_rd.get("kind") == "river" or (site_rd.get("river") or {}).get("in_grounds"))
            out["has_coast"] = bool(site_rd.get("kind") == "coast" or (site_rd.get("coast") or {}).get("in_grounds"))
        if unwalled_at_birth:
            if not built:
                out["reserved_curtain"] = copy.deepcopy(rc_eff)
            else:
                out["curtain_level"] = max(1, walls_level(works_built))
            if used_fallback:
                out["reserved_curtain_fallback"] = True
        out["terrace"] = _town_terrace(tc, g_)
        mo = _town_moat(tc, g_, out, plan)
        if mo is not None:
            out["moat"] = mo
        return out
    buildings += [
        _lot("Stables", "Castle", (30 + j(1.5)) * k, 22.5 * k, 11, 6, 180, "rect"),
        _lot("Kennels", "Castle", (40 + j(1.0)) * k, 22 * k, 5, 5, 180, "rect"),
        _lot("Barracks", "Castle", (68 + j(1.5)) * k, 23 * k, 13, 7, 180, "rect"),
        _lot("Smithy", "Castle", (22 + j(1.0)) * k, (42 + j(2.0)) * k, 8, 6, 90, "rect"),
        _lot("Chapel", "Castle", 78.5 * k, (55 + j(2.0)) * k, 7, 11, 270, "rect"),
        _lot("Storehouse", "Castle", (22 + j(1.0)) * k, (62 + j(2.0)) * k, 7, 8, 90, "rect"),
        _lot("Courtyard Well", "Castle", 44 * k, 33 * k, 3, 3, 0, "well"),
        _lot("Kitchen Garden", "Castle", (63 + j(1.5)) * k, (72 + j(1.5)) * k, 12, 9, 0, "garden"),
        _lot("Kitchen Garden", "Castle", (36 + j(1.5)) * k, (73 + j(1.5)) * k, 9, 7, 0, "garden"),
    ]

    movable = [b for b in buildings
               if b["shape"] in MOVABLE_SHAPES and b["name"] != "Keep"]
    site_lots = copy.deepcopy(movable) if site_rd is not None else None
    if unwalled_at_birth:
        keep_geom = _keep_clear_geom(c, keep_hw, keep_hl, massing)
        rc_geom = _reserved_band_geom(c, rc_eff, ring_lots)
        _place_movable_clear(
            movable, buildings, c, size, keep_geom, rc_geom, poi_name, keep_w, keep_l,
        )
        big_keep = True
    else:
        big_keep = (plan_has_own_ring
                    or any(_hits_box(b, c, c, keep_hw, keep_hl) for b in movable)
                    or max(keep_hw, keep_hl) > 0.25 * size)
        if big_keep:
            for b in movable:
                if not _hits_box(b, c, c, keep_hw, keep_hl):
                    continue
                if not _shove_outward(b, c, keep_hw, keep_hl, size):
                    print(f"[castle_grounds] {poi_name}: no room for "
                          f"{b['name']} beside a {keep_w:.0f}x{keep_l:.0f} keep "
                          f"in a {size:.0f} bailey — lot dropped")
                    buildings.remove(b)

    block_hw = keep_w / 2.0 + (MOAT_REACH if has_moat else 0.0)
    block_hl = keep_l / 2.0 + (MOAT_REACH if has_moat else 0.0)
    spine_end = c - block_hl - ROAD_GAP
    approach = []
    spine_top = spine_end
    door = keep_exterior_door(keep_lot.get("entrance"), massing)
    if door is not None and not (abs(door[0]) < DOOR_TOUCH
                                 and abs(door[1] + keep_l / 2.0) < DOOR_TOUCH):
        dx, dz = c + door[0], c + door[1]
        stop_z = dz - ROAD_GAP
        if has_moat:
            stop_z = min(stop_z, spine_end)
        if abs(door[0]) < DOOR_TOUCH:
            dx = c
            top = min(stop_z, spine_end)
        else:
            x_lo, x_hi = min(c, dx) - APPROACH_CLEAR, max(c, dx) + APPROACH_CLEAR
            front = [c + float(m["y1"]) for m in massing
                     if c + float(m["x1"]) < x_hi and c + float(m["x2"]) > x_lo]
            if has_moat:
                front.append(c - keep_l / 2.0 - MOAT_REACH)
            top = min([stop_z, spine_end] + [z - APPROACH_CLEAR for z in front])
            approach.append({"x1": c, "z1": top, "x2": dx, "z2": top, "type": "kings_road"})
        if stop_z > top + DOOR_TOUCH:
            approach.append({"x1": dx, "z1": top, "x2": dx, "z2": stop_z, "type": "kings_road"})
        half = APPROACH_CLEAR - 0.8
        blocked = any(
            _hits_box(b, (min(s["x1"], s["x2"]) + max(s["x1"], s["x2"])) / 2.0,
                      (min(s["z1"], s["z2"]) + max(s["z1"], s["z2"])) / 2.0,
                      abs(s["x2"] - s["x1"]) / 2.0 + half, abs(s["z2"] - s["z1"]) / 2.0 + half)
            for s in approach for b in buildings if b["name"] not in ("Keep", "Moat"))
        if blocked:
            approach = []
        else:
            spine_top = top
    roads = [
        {"x1": c, "z1": 8 * k, "x2": c, "z2": spine_top, "type": "kings_road"},
        {"x1": c, "z1": 30 * k, "x2": 30 * k, "z2": 26 * k, "type": "track"},
        {"x1": c, "z1": 30 * k, "x2": 40 * k, "z2": 25 * k, "type": "track"},
        {"x1": c, "z1": 30 * k, "x2": 68 * k, "z2": 27 * k, "type": "track"},
        {"x1": c, "z1": min(38 * k, spine_end), "x2": 26 * k, "z2": 43 * k, "type": "track"},
        {"x1": 26 * k, "z1": 43 * k, "x2": 26 * k, "z2": 61 * k, "type": "track"},
        {"x1": c, "z1": min(35 * k, spine_end), "x2": 74 * k, "z2": 54 * k, "type": "track"},
        {"x1": 74 * k, "z1": 54 * k, "x2": 62 * k, "z2": 68 * k, "type": "track"},
    ]

    if big_keep:
        kept = []
        for seg in roads:
            clipped = _clip_road(seg, c, c, block_hw + ROAD_GAP, block_hl + ROAD_GAP)
            if clipped is None:
                print(f"[castle_grounds] {poi_name}: a {seg['type']} ran wholly "
                      f"under the keep footprint — track dropped")
                continue
            kept.append(clipped)
        roads = kept
    roads += approach
    if site_rd is not None:
        # (P4c look fix L1) the outbuildings in the ward, placed from its own line (then the paths)
        # (S8) the moat as served: the keep's SERVED massing (db/keep_dims), as world_api hands build_moat
        try:
            from db.keep_dims import serve_keep

            sv = serve_keep(plan)
            moat_massing = sv["massing"] if sv else None
        except Exception:
            moat_massing = None
        # (Q1) the lots stand only where the gate's paths reach their doors: as laid, and (an unwalled
        # keep) with its curtain built later on the reserved line, so the lots are the same either way
        fixed = [b for b in buildings if not (b["shape"] in MOVABLE_SHAPES and b["name"] != "Keep")]
        states = [([keep_lot], None), ([keep_lot] + ring_lots, max(1, walls_level(works_built)))] \
            if (unwalled_at_birth and rc_eff is not None and not used_fallback) else [(fixed, None)]
        nat = _natural_of(plan, size, ground)
        reach = []
        for blds_, lvl_ in states:
            try:
                reach.append(_site_roads(size, c, plan, blds_, keep_lot, massing, door, rc_eff, moat_massing, lvl_, probe=True,
                                         nat=nat))
            except Exception as exc:    # (the reach is a preference: a throw lays the lots as before)
                print(f"[castle_grounds] {poi_name}: no reach field ({type(exc).__name__}: {exc})")
        placed = _site_lots(size, c, plan, site_lots, keep_lot, massing, rc_eff, poi_name, moat_massing, reach, nat=nat, door=door)
        if placed is not None:
            buildings = [b for b in buildings if not (b["shape"] in MOVABLE_SHAPES and b["name"] != "Keep")] + placed
        # (P4c C5) on its ground: one tree of roads from the real gate, not the template's fan; (S6) a
        # curtain built later on the reserved line keeps its line's gate and band for the paths
        roads = _site_roads(size, c, plan, buildings, keep_lot, massing, door, rc_eff, moat_massing,
                            max(1, walls_level(works_built)) if (built and unwalled_at_birth) else None, nat=nat) or roads

    out = {
        "name": f"Castle_{poi_id}",
        "kind": "castle_grounds",
        "size": size,
        "elevation_type": "plains",
        "has_coast": False,
        "has_river": False,
        "seed": zlib.crc32(poi_id.encode()) % 1_000_000,
        "buildings": buildings,
        "roads": roads,
    }
    gr_ = ((plan or {}).get("site") or {}).get("ground")
    if isinstance(gr_, dict):       # (PLAN_CT CT-7, S9) a packet castle's frame turn: grounds bearing b = compass b - turn
        out["turn_deg"] = round(float(gr_.get("turn_deg") or 0.0), 1)
    if site_rd is not None:
        out["has_river"] = bool(site_rd.get("kind") == "river" or (site_rd.get("river") or {}).get("in_grounds"))
        out["has_coast"] = bool(site_rd.get("kind") == "coast" or (site_rd.get("coast") or {}).get("in_grounds"))
    if unwalled_at_birth:
        if not built:
            out["reserved_curtain"] = copy.deepcopy(rc_eff)
        else:
            out["curtain_level"] = max(1, walls_level(works_built))
        if used_fallback:
            out["reserved_curtain_fallback"] = True
    if site_rd is not None and nat is not None:
        _with_ring(out, plan, nat, moat_massing)     # (S3) the ring its lots and paths kept off, as served
    return out


def _lot_key(b):
    """A lot's geometry, for telling whether two layouts hold the same lots."""
    return (b.get("name"), b.get("shape"),
            round(float(b["x"]), 3), round(float(b["z"]), 3),
            round(float(b["w"]), 3), round(float(b["l"]), 3),
            round(float(b.get("angle", 0.0) or 0.0), 3))


def _fresh_roads(poi_id, plan, buildings):
    """This code's roads for a fort whose cached lots are the ones this code
    would build (the old inner moat's lots aside, the ring as repaired), else
    None. A cached layout's roads were laid round the moat that used to hug
    the keep; with the water out beyond the curtain the bailey's king's road
    runs on to the keep's door as a moatless keep's does."""
    try:
        fresh = build_castle_grounds_layout(poi_id, "", 0.0, 0.0, plan=plan, town=False)
    except Exception as exc:
        print(f"[castle_moat] no fresh roads for {poi_id}: {exc}")
        return None
    mine = [_lot_key(b) for b in buildings if b.get("shape") != "moat"]
    theirs = [_lot_key(b) for b in fresh["buildings"]]
    if len(mine) != len(theirs):
        return None
    for a, b in zip(mine, theirs):
        if a[:2] != b[:2] or any(abs(p - q) > 2e-3 for p, q in zip(a[2:], b[2:])):
            return None
    return fresh["roads"]


def serve_grounds_layout(layout, plan=None, keep_massing=None, keep_door=None, poi_id=None):
    """The castle grounds AS SERVED — world_api hands the client this, never
    the cache: a shallow copy of `layout` (the cached dict is not touched, the
    file never rewritten) with

    1. the template ring's runs meeting their drums and gatehouse
       (repair_template_curtain): a bailey cached before the formula was
       mended had every corner open;
    2. a moated castle's MOAT out beyond its curtain (db/castle_moat.py:
       `moat` on the layout), the king's road bridged over it and every other
       road stopped at its bank. A layout cached with the old inner moat has
       its roads laid afresh when its lots are this code's own (they were
       shaped round the water at the keep's foot).

    `keep_massing` is the Keep lot's served massing (db/keep_dims.serve_keep)
    — a walled plan's curtain as the client draws it; `keep_door` the Keep
    lot's door in world_api's `doors`. Anything but castle grounds comes back
    as it was."""
    if not isinstance(layout, dict) or layout.get("kind") != "castle_grounds":
        return layout
    out = dict(layout)
    out.pop("curtain_repaired", None)
    if not layout.get("curtain_level") or layout.get("reserved_curtain_fallback"):
        blds, moved = repair_template_curtain(layout.get("buildings") or [])
        out["buildings"] = blds
        if moved:
            out["curtain_repaired"] = moved
    else:
        blds = list(layout.get("buildings") or [])
        out["buildings"] = blds
    if layout.get("town_read"):
        return out      # (PLAN_CT2 T4a) the town's own moat and roads (`moat` already on the layout): never built again
    if not (plan and (plan.get("style") or {}).get("moat")):
        return out
    if poi_id is None:
        name = str(layout.get("name") or "")
        poi_id = name[len("Castle_"):] if name.startswith("Castle_") else None
    if poi_id and any(b.get("shape") == "moat" for b in blds) and not plan.get("curtain"):
        roads = _fresh_roads(poi_id, plan, blds)
        if roads is not None:
            out["roads"] = roads
    try:
        from db.castle_moat import build_moat

        moat, roads = build_moat(out, plan, keep_massing, keep_door)
    except Exception as exc:
        print(f"[castle_moat] no moat served for {poi_id}: {type(exc).__name__}: {exc}")
        return out
    if moat is not None:
        out["moat"] = moat
        out["roads"] = roads
    return out


def _raze_interior(conn, bid):
    """Drop a structure's rooms/windows/asset points, stepping any occupant
    of a doomed room out into the structure first."""
    occupants = []
    occ_res = conn.execute(
        """
        MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode {id: $id})
        WHERE r.type = 'Room'
        RETURN DISTINCT c.id
        """, {"id": bid})
    while occ_res.has_next():
        occupants.append(occ_res.get_next()[0])
    for cid in occupants:
        conn.execute(
            "MATCH (c:Character {id: $cid})-[loc:LOCATED_IN]->(:LocationNode) DELETE loc",
            {"cid": cid})
        conn.execute(
            "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $id}) "
            "CREATE (c)-[:LOCATED_IN]->(b)", {"cid": cid, "id": bid})

    conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode)
        WHERE a.type = 'AssetPoint'
        DETACH DELETE a
        """, {"id": bid})
    conn.execute(
        """
        MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(x:LocationNode)
        WHERE x.type IN ['Room', 'Window']
        DETACH DELETE x
        """, {"id": bid})
    return occupants


def _reparent_room_items(conn, bid):
    """Letters on a table and the drama lane's planted evidence hang off the
    ROOM they lie in (ItemNode)-[:ITEM_AT]->(LocationNode). A raze deletes
    that room and the edge with it, and the letter becomes unfindable —
    owned by nobody, lying nowhere. Move them up onto the structure first;
    the post and deed readers both accept a structure node."""
    items = []
    try:
        res = conn.execute(
            """
            MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode)
                  <-[:CONTAINS]-(b:LocationNode {id: $id})
            WHERE r.type = 'Room'
            RETURN DISTINCT i.id ORDER BY i.id
            """, {"id": bid})
        while res.has_next():
            items.append(res.get_next()[0])
    except Exception as exc:
        # A world forged before the item tables existed has nothing to save.
        print(f"[castle_grounds] item sweep skipped for {bid}: {exc}")
        return 0
    for iid in items:
        conn.execute(
            "MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r",
            {"i": iid})
        conn.execute(
            "MATCH (i:ItemNode {id: $i}), (b:LocationNode {id: $id}) "
            "CREATE (i)-[:ITEM_AT]->(b)", {"i": iid, "id": bid})
    return len(items)


def _clear_muster_at(conn, bid, fort_name):
    """A planned trip waits for the lord in a named ROOM (travel_api stores
    {"muster": {"node": <room id>}} in GameState.pending_trip). Raze that
    room and the muster points at a node that no longer exists: the lord can
    never stand at it, so the trip can never set out and the gold stays
    spent. Refund and drop it before the stone comes down."""
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.pending_trip")
        raw = res.get_next()[0] if res.has_next() else None
    except Exception:
        return False        # no such column on a world that never travelled
    if not raw:
        return False
    try:
        pending = json.loads(raw)
    except (TypeError, ValueError):
        return False
    node = ((pending or {}).get("muster") or {}).get("node")
    if not node:
        return False

    rooms = set()
    res = conn.execute(
        "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id", {"id": bid})
    while res.has_next():
        rooms.add(res.get_next()[0])
    if node not in rooms:
        return False

    row = pending.get("row") or {}
    done = False
    try:
        import travel_api
        # Only through travel_api's own helpers when they hold OUR connection
        # — they read and write a module-global one, which is unset when the
        # doctors run from the forge.
        if getattr(travel_api, "_conn", None) is conn:
            travel_api._refund_pending(pending)
            travel_api._clear_ride_summons(row)
            travel_api._save_pending(None)
            done = True
    except Exception as exc:
        print(f"[castle_grounds] travel_api muster clear unavailable: {exc}")
    if not done:
        # The same three steps by hand: gold back, invitations withdrawn,
        # standing plan dropped.
        cost = int(pending.get("gold_cost") or 0)
        pid = row.get("char_id")
        if cost > 0 and pid:
            from db import purse
            purse.transfer(conn, None, (purse.CHAR, pid), cost,
                           why="provisions_refund")
        try:
            from db import idle_engine as ie
            for cid in (row.get("party") or {}).get("companions") or []:
                note = ie._notes.get(cid) or {}
                if (note.get("summons") or {}).get("kind") == "ride":
                    note.pop("summons", None)
        except Exception:
            pass
        conn.execute("MATCH (g:GameState) SET g.pending_trip = $t", {"t": ""})
    print(f"[castle_grounds] {fort_name}: the standing muster assembled in a "
          f"room about to be razed — trip cancelled, "
          f"{int(pending.get('gold_cost') or 0)}g refunded.")
    return True


def upgrade_legacy_castles(conn):
    """Regenerate every fortification keep whose interior predates the
    current CastlePlan version (including pre-plan Norman keeps and the
    Workshop-era ones). Idempotent: plan-built keeps at the current version
    are left alone."""
    from db.generate_on_demand import _insert_nodes_edges, ASSETS_TIER3_DIR
    from db.castle_plan import (PLAN_VERSION, drop_cached_plan, emit_interior, ensure_castle_plan,
                                load_cached_plan)
    from db.keep_dims import same_footprints

    keeps = []
    res = conn.execute(
        """
        MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)
        WHERE p.type = 'Fortification' AND b.type = 'Structure'
              AND b.blob CONTAINS '"charter_subcategory": "Keep"'
        RETURN DISTINCT b.id, b.blob, b.elevation, p.id, p.name
        """)
    while res.has_next():
        keeps.append(res.get_next())

    upgraded = 0
    for bid, blob_str, elevation, fort_id, fort_name in keeps:
        try:
            blob = json.loads(blob_str) if blob_str else {}
        except (TypeError, ValueError):
            blob = {}
        if blob.get("castle_plan_version") == PLAN_VERSION:
            continue

        t_start = time.perf_counter()

        # The cached plan when it loads at this version (a v11 plan is lofted
        # in place by load_cached_plan: the castle keeps its shape); else a
        # fresh plan (roster-sized — households are ensured before this runs).
        plan = load_cached_plan(fort_id)
        if plan is None:
            drop_cached_plan(fort_id)
            plan = ensure_castle_plan(conn, fort_id)

        # The grounds layout must agree with the new keep footprint. One that
        # already does is KEPT: deleted, the keep's first entry (before any
        # settlement fetch lays the grounds again) is served no Keep lot, so
        # no shell and no Roof view (world_api._keep_lot_for).
        layout_path = os.path.join(ASSETS_TIER3_DIR, f"{fort_id}_layout.json")
        keep_lot = None
        try:
            with open(layout_path, "r", encoding="utf-8") as f:
                keep_lot = next((b for b in json.load(f).get("buildings") or []
                                 if b.get("name") == "Keep"), None)
        except (OSError, ValueError, AttributeError):
            pass
        # (P4c A7: and its ground, which the regenerated layout writes again for its own plan)
        stale_ground = [os.path.join(ASSETS_TIER3_DIR, f"{fort_id}_heightmap.bin")] if plan.get("site") else []
        layout_stands = bool(keep_lot and keep_lot.get("massing")
                             and same_footprints(keep_lot["massing"], plan.get("massing")))
        for stale in [] if layout_stands else [layout_path] + stale_ground:
            try:
                os.remove(stale)
            except OSError:
                pass

        # Everything that POINTS INTO a doomed room must be dealt with while
        # the rooms still exist — _raze_interior DETACH DELETEs them and any
        # edge that named one is simply gone.
        _clear_muster_at(conn, bid, fort_name)
        moved_items = _reparent_room_items(conn, bid)

        # THE ROOMS KEEP THEIR IDS (the lofts, 2026-11-21): a re-emit on a plan that
        # keeps the layout must not remint them, or every id that names a room goes
        # dangling - a council sitting on the calendar called the table to a razed
        # hall ("unable to walk"), standing orders, sightings, keys cut for a door.
        # A room keeps its id where its plan key is unique in the old keep and the
        # new plan gives that key the same role; anything else (a loft) mints.
        old_rooms = {}
        res = conn.execute(
            "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id", {"id": bid})
        while res.has_next():
            rid_o, rblob = res.get_next()
            try:
                rb = json.loads(rblob) if isinstance(rblob, str) and rblob else {}
            except (TypeError, ValueError):
                rb = {}
            if isinstance(rb, dict) and rb.get("plan_key"):
                old_rooms.setdefault(rb["plan_key"], []).append((rid_o, rb.get("room_role")))
        kinds = {r.get("key"): r.get("kind") for r in plan.get("rooms") or []}
        keep_ids = {k: v[0][0] for k, v in old_rooms.items()
                    if len(v) == 1 and k in kinds and v[0][1] == kinds[k]}

        stepped_out = _raze_interior(conn, bid)

        # The keep stands at the CENTRE of the bailey, so its anchor is
        # grounds_size/2 (that is what both emit paths use — the lot path in
        # generate_on_demand._build_slot_nodes and the POI path's
        # anchor_x = plan["grounds_size"] / 2.0). A grounds that grew with the
        # new plan leaves the old anchor — 50.0 on a legacy 100 bailey — half
        # a bailey off, and every room would be emitted there. The node's
        # world x/y is unaffected: it is sx + (local_x - size/2) * 0.015, and
        # a centred keep contributes zero offset at any size.
        anchor = float(plan.get("grounds_size") or GROUNDS_SIZE) / 2.0
        old_anchor = (float(blob.get("local_x", 50.0)),
                      float(blob.get("local_y", 50.0)))
        blob["local_x"] = anchor
        blob["local_y"] = anchor
        blob["castle_plan_version"] = PLAN_VERSION
        blob.pop("noble_lodging_v", None)    # the new rooms are lodged afresh (rehouse_keep stamps it again)
        blob["bed_rows_v"] = 1   # laid by THE BEDS STAND AGAINST THE WALLS; 1, not noble_lodging.BED_ROWS_VERSION: its v2 pass (the guard rooms) runs once on it
        params = {"id": bid, "w": float(plan["width"]),
                  "l": float(plan["length"]), "blob": json.dumps(blob),
                  "lx": anchor, "ly": anchor}
        try:
            conn.execute(
                "MATCH (b:LocationNode {id: $id}) "
                "SET b.width = $w, b.height = $l, b.blob = $blob, "
                "b.local_x = $lx, b.local_y = $ly", params)
        except Exception as exc:
            # A missing column rolls the whole statement back in kuzu — fall
            # back to the columns every world is certain to carry.
            print(f"[castle_grounds] anchor columns not written for {bid}: {exc}")
            conn.execute(
                "MATCH (b:LocationNode {id: $id}) "
                "SET b.width = $w, b.height = $l, b.blob = $blob", params)
        if abs(old_anchor[0] - anchor) > 0.01 or abs(old_anchor[1] - anchor) > 0.01:
            print(f"[castle_grounds] {fort_name}: keep anchor moved "
                  f"({old_anchor[0]:.1f}, {old_anchor[1]:.1f}) -> "
                  f"({anchor:.1f}, {anchor:.1f}) for a "
                  f"{float(plan.get('grounds_size') or GROUNDS_SIZE):.0f} bailey.")

        new_nodes = []
        new_edges = []
        emit_interior(
            plan, new_nodes, new_edges, bid, anchor, anchor,
            float(blob.get("angle", 0.0)), float(elevation or 0.0), fort_id,
            keep_ids=keep_ids)
        conn.execute("BEGIN TRANSACTION")
        try:
            _insert_nodes_edges(conn, new_nodes, new_edges)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

        # The old bedrooms died with the old plan, so every SLEEPS_AT this
        # keep held is now dangling. Deal the beds again at once rather than
        # leaving it to the next visit — the idle lane reads SLEEPS_AT long
        # before anyone walks in: the plan's owners and the nobles' lodging
        # first (assign_castle_rooms, which runs rehouse_keep), then the rest.
        # WHILE the occupants still stand on the Structure: the sleep pass
        # deals beds to the souls LOCATED_IN it, and LOCATED_IN does not nest.
        try:
            from db import castle_household_assign, sleep_assign
            castle_household_assign.assign_castle_rooms(conn, bid)
            sleep_assign.ensure_sleep_assignments(conn, bid)
        except Exception as exc:
            print(f"[castle_grounds] sleep reassignment skipped for {bid}: {exc}")

        # Then whoever stood in a razed room (the player on the old walk, a
        # guard on watch) stands in the new keep's entrance room, not in the
        # bare Structure (the loft pass, 2026-11-21: plan v12 raises the walks).
        # At boot (world_doctors KEEPS band) no live location map exists yet;
        # the doctor is not run with a server live.
        ent_key = (plan.get("entrance") or {}).get("room")
        ent_rid = next((n["id"] for n in new_nodes if n.get("type") == "Room"
                        and (n.get("blob") or {}).get("plan_key") == ent_key), None)
        for cid in (stepped_out or []) if ent_rid else []:
            still = conn.execute(
                "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(b:LocationNode {id: $id}) RETURN c.id",
                {"cid": cid, "id": bid})
            if not still.has_next():
                continue                  # (the lodging pass already stood her elsewhere)
            conn.execute(
                "MATCH (c:Character {id: $cid})-[loc:LOCATED_IN]->(b:LocationNode {id: $id}) DELETE loc",
                {"cid": cid, "id": bid})
            conn.execute(
                "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                "CREATE (c)-[:LOCATED_IN]->(r)", {"cid": cid, "rid": ent_rid})

        upgraded += 1
        print(f"Rebuilt {fort_name} on plan v{PLAN_VERSION} "
              f"({plan['width']:.0f}x{plan['length']:.0f}, "
              f"{len(plan['rooms'])} rooms"
              f"{f', {moved_items} item(s) moved up' if moved_items else ''}).")
        print(f"[castle_plan] upgraded {fort_name} in "
              f"{time.perf_counter() - t_start:.2f}s")

    if upgraded:
        print(f"Upgraded {upgraded} castle keeps to plan v{PLAN_VERSION}.")
    return upgraded


def upgrade_legacy_keeps(conn):
    """Backwards-compatible alias — the plan-version upgrade covers the old
    Workshop-era and pre-renumber detections."""
    return upgrade_legacy_castles(conn)


def dedupe_fort_keeps(conn):
    """Some forts grew TWO keep structures (the old POI path and the lot path
    both fired before they were unified). Keep the one with the most
    residents — rooms as tiebreak — move everyone across, raze and drop the
    ghost. Idempotent; the layout sanitizer re-links on next serve."""
    by_fort = {}
    res = conn.execute(
        """
        MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)
        WHERE p.type = 'Fortification' AND b.type = 'Structure'
              AND b.blob CONTAINS '"charter_subcategory": "Keep"'
        RETURN p.id, b.id
        """)
    while res.has_next():
        fid, bid = res.get_next()
        by_fort.setdefault(fid, []).append(bid)

    dropped = 0
    for fid, bids in by_fort.items():
        if len(bids) < 2:
            continue
        scored = []
        for bid in bids:
            r1 = conn.execute(
                "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
                "RETURN count(c)", {"id": bid})
            n_res = r1.get_next()[0] if r1.has_next() else 0
            r2 = conn.execute(
                "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN count(r)", {"id": bid})
            n_rooms = r2.get_next()[0] if r2.has_next() else 0
            scored.append((n_res, n_rooms, bid))
        scored.sort(reverse=True)
        survivor = scored[0][2]
        for _n, _r, ghost in scored[1:]:
            # Everyone out of the ghost and into the real keep.
            movers = []
            occ = conn.execute(
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE l.id = $id RETURN c.id", {"id": ghost})
            while occ.has_next():
                movers.append(occ.get_next()[0])
            occ = conn.execute(
                """
                MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)
                      <-[:CONTAINS]-(b:LocationNode {id: $id})
                RETURN c.id
                """, {"id": ghost})
            while occ.has_next():
                movers.append(occ.get_next()[0])
            for cid in movers:
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->(:LocationNode) "
                    "DELETE l", {"cid": cid})
                conn.execute(
                    "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $sid}) "
                    "CREATE (c)-[:LOCATED_IN]->(b)", {"cid": cid, "sid": survivor})
            _raze_interior(conn, ghost)
            conn.execute(
                "MATCH (b:LocationNode {id: $id}) DETACH DELETE b", {"id": ghost})
            dropped += 1

    if dropped:
        print(f"Deduped {dropped} ghost keep structure(s).")
    return dropped


def repair_stale_counties(conn):
    """The database carries stale duplicate County rows from an older world
    pass — memberless, mostly unreferenced, but they poison type-filtered
    scans. Delete the ones NOTHING points at; the referenced ones (a
    Turn-0 title capital can dangle on one) are left for a proper realm
    repair. Idempotent."""
    stale = []
    res = conn.execute(
        "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id")
    while res.has_next():
        stale.append(res.get_next()[0])

    removed = 0
    for cid in stale:
        # Any relationship at all keeps the row (checked per-row: chained
        # multi-pattern predicates are unreliable in this kuzu build).
        r = conn.execute(
            "MATCH (c:LocationNode {id: $id})-[e]-() RETURN count(e)", {"id": cid})
        n_edges = r.get_next()[0] if r.has_next() else 0
        if n_edges == 0:
            conn.execute(
                "MATCH (c:LocationNode {id: $id}) DELETE c", {"id": cid})
            removed += 1
    if removed:
        print(f"Removed {removed} stale unreferenced County rows.")
    return removed
