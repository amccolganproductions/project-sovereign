"""
Room catalog for plan-built castles: chamber sizing, bed assets, furnishing
manifests. The heavyweight adjacency/style catalog lands with the quadrangle
tiers; this covers what tower keeps need.
"""
import math
import re

# Preferred slice width (m) per chamber kind when packing a floor strip.
CHAMBER_PREF_W = {
    "canopy_chamber": 5.2,
    "lord_chamber": 6.4,
    "officer_chamber": 4.0,   # castle grammar: a lodging cell is 4 x 6
    "lodging_chamber": 4.0,   # shared two to a cell (castle_grammar.budget.pair_lodgings)
    "servant_dorm": 6.2,
    "guest_chamber": 4.0,
    "great_chamber": 5.8,
    # The council hall wants a board with people down both sides of it, so it
    # takes roughly three chambers' worth of a range. The war room is a map
    # table and standing men — it had NO entry at all and silently defaulted to
    # 3.4 m, which is why the promised map table never had room to exist.
    "council": 9.0,
    "war_room": 5.4,
}
CHAMBER_MIN_W = 2.6

# THE ONE FOOTPRINT TABLE (2026-10-18). Every piece castle_plan stands, as
# (half its width across its facing, half its depth along it), read off the
# client's prop parts (interiorProps.ts SPECS) and never SMALLER than the box
# the client's de-clip (InteriorTier declipRoom: propFootprint's half extent
# plus its centre offset) draws round it — a piece the backend placed legally
# then has no reason to be pushed by the client. A piece with no facing is
# taken as a circle of its larger half (the client turns it to the room's
# middle). Unknown names: FOOTPRINT_DEFAULT.
#
# There were TWO tables (this one, for the lights, and a separate
# ASSET_DEPTH for the furnishers) and they disagreed (a canopy bed 1.3 deep in
# one and 1.25 in the other, a horse 0.7 and 1.1); ASSET_DEPTH is now DERIVED
# from this one below so they cannot drift again. Client effective half
# depths the backend was short of, raised here: Bed 1.035 (the headboard),
# Wash Tub 0.475, Cook's and Dough Table 0.475, Brazier 0.35, Horse 1.13.
FOOTPRINT = {
    "Lord's Bed": (0.7, 1.25), "Canopy Bed": (0.7, 1.3), "Bed": (0.55, 1.035),
    "Cot": (0.45, 0.9), "Bunk Bed": (0.5, 1.0), "Trundle Bed": (0.48, 0.88),
    "Straw Pallet": (0.45, 0.95),
    # THE ROLLS ARE PUT AWAY (rack_spot, below): the shelf unit a common
    # room's rolled pallets are stacked on by day (interiorProps rollrack).
    "Roll Rack": (0.66, 0.43),
    # A cradle is a FURNISHING an infant is laid in, never a bed in the
    # sleeping-capacity sense — it is deliberately absent from BED_CAPACITY /
    # BED_ASSET_CAPACITY so no adult can ever be dealt one. Depth mirrors
    # poi_generator's cottage cradle (0.5).
    "Cradle": (0.35, 0.5),
    "Chest": (0.5, 0.33), "Writing Desk": (0.63, 0.38), "Cupboard": (0.62, 0.28),
    "Shelf": (0.6, 0.22), "Tapestry": (0.95, 0.06), "Banner": (0.95, 0.06),
    "Candle Stand": (0.35, 0.2), "Candelabrum": (0.4, 0.3), "Rushlight Holder": (0.2, 0.15),
    "Washbasin": (0.35, 0.31), "Stool": (0.25, 0.21), "Weapon Rack": (0.7, 0.16),
    "Hearth": (0.85, 0.5), "Bread Oven": (0.75, 0.65), "Counter": (1.1, 0.38),
    "Horse Stall": (0.9, 1.0), "Horse": (0.35, 1.13), "Cook's Table": (0.75, 0.48),
    "Dough Table": (0.75, 0.48), "Butcher Block": (0.4, 0.35), "Counting Table": (0.63, 0.4),
    "Lectern": (0.35, 0.3), "Barrel": (0.42, 0.42), "Beer Barrel": (0.42, 0.42),
    "Sack Pile": (0.5, 0.45), "Workbench": (0.9, 0.43), "Throne": (0.45, 0.45),
    "Dais": (1.4, 0.95), "Refectory Table": (1.2, 0.55), "Table": (0.75, 0.48),
    "Chair": (0.3, 0.3), "Bench": (0.8, 0.2), "Map Table": (0.86, 0.46),
    # THE ROUND COUNCIL TABLE (user, 2026-11-30: "Drum towers, let the council
    # have a round table"): laid UNFACED, so it is the disc of its radius (the
    # client draws it 2.8 m across, interiorProps roundtable). Sized by the seat
    # pitch: ten chairs and the throne round it, a hand apart (castle_plan).
    "Round Table": (1.4, 1.4),
    "Pews Row": (1.0, 0.72), "High Altar": (0.8, 0.45), "Prayer Niche": (0.6, 0.3),
    "Altar Stone": (0.7, 0.45), "Idol Post": (0.3, 0.3), "Brazier": (0.35, 0.35),
    "Well Head": (0.6, 0.6), "Training Post": (0.3, 0.2), "Watch Post": (0.3, 0.2),
    "Crate": (0.42, 0.42), "Crate Stack": (0.6, 0.5), "Hanging Herbs": (0.25, 0.25),
    "Cauldron": (0.4, 0.4), "Wash Tub": (0.5, 0.5), "Basket": (0.3, 0.3),
    "Hay Pile": (0.8, 0.8), "Prison Cell Door": (0.75, 0.1), "Hanging Lamp": (0.25, 0.25),
    "Wall Sconce": (0.15, 0.15), "Torch Bracket": (0.15, 0.15), "Lantern": (0.15, 0.15),
    "Sanctuary Lamp": (0.2, 0.2), "Cresset": (0.3, 0.3),
    # the cell block (castle_plan's "cell" and gaol-passage furnishing): the
    # cell's straw is laid along a wall, never as a bed (it is no bed capacity).
    "Straw Bed": (0.46, 0.95), "Slop Bucket": (0.2, 0.2), "Water Bucket": (0.2, 0.2),
    "Wall Shackles": (0.3, 0.1), "Broom": (0.15, 0.12),
}
FOOTPRINT_DEFAULT = (0.5, 0.5)

# A wall-mounted fitting's point is ON the wall's inner face (the client draws
# its bracket out from there — poi_generator's Wall Sconce is 0.03 for the
# same reason), so it stands off the wall by this, not by its footprint.
ON_WALL_DEPTH = 0.03
_ON_WALL = ("Wall Sconce", "Torch Bracket", "Lantern", "Sanctuary Lamp", "Wall Shackles")

# Half-depth used to keep a wall-placed prop's back flush to the wall face,
# DERIVED from FOOTPRINT (above) for EVERY name it holds (a wall fitting: ON
# the face). It used to list a fixed 39 names, and castle_windows.piece_behind
# (ASSET_DEPTH.get(name, 0.4)) then measured a Bread Oven, a Hearth and a
# Counter at 0.4 when wall_depth stood them at 0.65 / 0.5 / 0.38 off the wall:
# an oven on an outer wall stood too far in to be "against" it, and a window
# was cut straight through it (review 2026-10-18). landmark_plans keeps its
# own DEPTH table ahead of this one, so no landmark piece moves.
ASSET_DEPTH = {
    name: (ON_WALL_DEPTH if name in _ON_WALL else hd)
    for name, (_hw, hd) in FOOTPRINT.items()
}


def wall_depth(name):
    """How far a piece laid against a wall stands its point off the wall's
    face: its own FOOTPRINT half-depth (a wall fitting: ON the face). The
    castle's furnishers use this for every piece, so a hearth or an oven is
    no longer stood a tenth of a metre inside its own wall."""
    if name in _ON_WALL:
        return ON_WALL_DEPTH
    return FOOTPRINT.get(name, FOOTPRINT_DEFAULT)[1]


WALL_CLEAR = 0.18
# WALL_CLEAR is measured from the room's outline, for a wall whose inner face
# stands BASE_INNER inside it: every partition (half of WALL_THICKNESS 0.22,
# less) and every wall of a building that is not a tall castle (WALL_INSET
# 0.06 + 0.11). A tall castle's outer and court walls stand CENTRED on the
# outline (db/keep_dims.py THE SHELL'S FACES), their inner faces half their
# thickness in.
BASE_INNER = 0.17


def wall_inset(cls, turret=False):
    """How much further than BASE_INNER a tall castle's wall of class `cls`
    (keep_dims._Classes: 0 open air, 1 a court, 2 another room) stands inside
    its room — what castle_plan._furnish_rect takes off that side of the rect
    the furnishers work in, so WALL_CLEAR holds against the real face. A
    turret room's (keep_dims.is_turret_room) outer and court walls are its
    thinner TURRET_WALL. A partition: nothing."""
    from db import keep_dims as kd
    if cls == 2:
        return 0.0
    thick = kd.TURRET_WALL if turret else kd.OUTER_WALL if cls == 0 else kd.COURT_WALL
    return round(max(0.0, thick - kd.wall_face(thick) - BASE_INNER), 6)


class WallRect(list):
    """A room's [x1, y1, x2, y2], carrying per side (`inset`: N = y2, S = y1,
    W = x1, E = x2) how much further inside the room that side's wall stands
    than BASE_INNER (castle_plan._furnish_rect). It unpacks and indexes as the
    plain rect it is, so every size a furnisher reads off it is the room's;
    only what is laid against a wall reads the inset (side_inset). A plain
    list or tuple has none."""

    def __init__(self, rect, inset=None):
        super().__init__(rect)
        self.inset = {s: float(v) for s, v in (inset or {}).items()}


def side_inset(rect, side):
    """How much further in than WALL_CLEAR assumes wall `side` of `rect`
    stands (WallRect); 0 for a plain rect."""
    return getattr(rect, "inset", {}).get(side, 0.0)


def _wall_spot(rect, side, t, off):
    """Point `off` in from wall `side` at parameter t along it, plus the
    wall's inward normal. `off` is measured for a wall whose inner face stands
    BASE_INNER in; a WallRect's side may stand further in (side_inset)."""
    off = off + side_inset(rect, side)
    x1, y1, x2, y2 = rect
    if side == "N":
        return x1 + (x2 - x1) * t, y2 - off, (0.0, -1.0)
    if side == "S":
        return x1 + (x2 - x1) * t, y1 + off, (0.0, 1.0)
    if side == "W":
        return x1 + off, y1 + (y2 - y1) * t, (1.0, 0.0)
    return x2 - off, y1 + (y2 - y1) * t, (-1.0, 0.0)


SIDE_OPP = {"N": "S", "S": "N", "E": "W", "W": "E"}
SIDES = ("N", "S", "W", "E")
INWARD = {"N": (0.0, -1.0), "S": (0.0, 1.0), "W": (1.0, 0.0), "E": (-1.0, 0.0)}


def _avoid_pts(avoid, radius):
    """Normalise an `avoid` list to (x, y, clear_r) triples.

    A doorway's keep-clear radius is the DOOR'S OWN — castle_grammar.doors
    .CLEAR_R runs 1.0 for a small door to 2.5 for a portal — and callers pass
    it as the third element. One blanket radius for every door was the bug:
    a hall's portal needs two and a half metres and got 0.9. A bare (x, y)
    pair still works and keeps the caller's `radius`, so nothing older breaks.
    """
    pts = []
    for a in avoid or ():
        if len(a) >= 3:
            pts.append((float(a[0]), float(a[1]), float(a[2])))
        else:
            pts.append((float(a[0]), float(a[1]), float(radius)))
    return pts


def _t_ladder(rect, side, t):
    """The parameters tried along a wall: t itself, then out from it in
    alternating steps of about a quarter metre, across the whole wall (a
    piece that overhangs a corner is refused by `Fitter.fits`, not by the
    ladder). Shared so every furnisher slides identically."""
    x1, y1, x2, y2 = rect
    span = (x2 - x1) if side in ("N", "S") else (y2 - y1)
    step = 0.25 / max(span, 0.5)
    cands = [t]
    for k in range(1, int(1.0 / step) + 2):
        for s in (1.0, -1.0):
            tc = t + s * step * k
            if 0.0 <= tc <= 1.0:
                cands.append(tc)
    return cands


def wall_order(side):
    """The wall itself, then its opposite, then the other two — the order a
    wall-placed prop tries when its own wall is blocked by a doorway.
    Geometry only: no rng, so the plan stays reproducible from its seed."""
    opp = SIDE_OPP.get(side, "S")
    return [side, opp] + [s for s in SIDES if s != side and s != opp]


# ---- THE FOOTPRINT LAW (2026-10-18, the fourth placement attempt) ----------
#
# A piece of furniture is a RECTANGLE, never a point. Three fixes before this
# one tested a piece's CENTRE against a door's DISC: a Lord's Bed stands
# WALL_CLEAR + 1.25 = 1.43 m off its wall and a normal door's disc is 1.3 m,
# so a bed centred square on a doorway "cleared" it, and the player found one
# laid across the Lily Room's door. Every furnisher now asks `Fitter.fits`:
# the piece's FOOTPRINT (turned to its facing) stands inside the room's inner
# wall faces, clear of every doorway's KEEP-OUT (the opening's width plus
# 0.3 m a side, the door's own CLEAR_R deep into this room), and clear of
# every piece already placed in the room — beds, cradles, the fixed
# furnishing, the solar's map table and the chamber's decor share ONE list.
#
# Designed co-locations are named, never guessed: a throne stands on its
# dais, a horse in its stall, the council's chair at the head of its board, a
# trundle pulls out from under its bed's foot, a seat tucks under its table, a
# wall fitting or a pair of shackles hangs over anything that does not rise
# to it, and the hanging herbs and lamps hang from the ceiling over all.

_EXEMPT_PAIRS = frozenset({
    frozenset(("Throne", "Dais")),            # the lord's chair ON the dais
    frozenset(("Horse", "Horse Stall")),      # the horse IN its stall
    frozenset(("Throne", "Refectory Table")),  # the council's head of the board
    frozenset(("Banner", "Dais")),            # the hall's banners behind the dais
    frozenset(("Tapestry", "Dais")),
})
CEILING_HUNG = frozenset({"Hanging Herbs", "Hanging Lamp"})
# Laid FLAT on the floor: the client draws a cell's straw with no part above
# ankle height and gives it no collision box (interiorProps.propFootprint
# skips parts under 0.25 m), so nobody is ever blocked by it — it keeps out of
# a doorway's OPENING (like a wall fitting), not the floor in front of it, and
# it is held to the room's OUTLINE rather than its walls' inner faces: an
# edge of straw under a wall is hidden in the wall's own mass. A 2 x 2 m gaol
# cell has no floor a grille's step does not reach, and inside its walls'
# faces no 1.9 m of straw at all.
FLAT_PIECES = frozenset({"Straw Bed"})
_WALL_HUNG = frozenset(_ON_WALL)
_SEATS = frozenset({"Chair", "Stool", "Bench", "Throne"})
_BOARDS = frozenset({"Table", "Refectory Table", "Round Table", "Map Table", "Writing Desk",
                     "Counting Table", "Cook's Table", "Dough Table"})
_BEDSTEADS = frozenset({"Bed", "Lord's Bed", "Canopy Bed"})
# How far a seat may tuck under its board (the client's de-clip allows 0.22
# for a tucked seat) and a trundle under its bed's foot.
_TUCK = 0.3
# Touching is not overlapping.
FIT_TOL = 0.02
# A piece shed from its group may stand only this near what is left of the
# group — never wherever the room happens to have a free spot.
SHED_REACH = 1.5
_INF = float("inf")


class Shape:
    """A footprint in one frame: a box (centre, unit depth axis u = the
    piece's facing, half width `hw` across it, half depth `hd` along it) or,
    for an unfaced piece, a disc of radius `r`."""
    __slots__ = ("name", "cx", "cy", "ux", "uy", "hw", "hd", "r", "opening")

    def __init__(self, name, cx, cy, ux=0.0, uy=1.0, hw=0.0, hd=0.0, r=None):
        self.name, self.cx, self.cy = name, float(cx), float(cy)
        self.ux, self.uy, self.hw, self.hd, self.r = ux, uy, hw, hd, r
        self.opening = None

    def extent(self):
        """Half extents along plan x and y."""
        if self.r is not None:
            return self.r, self.r
        ax, ay = abs(self.ux), abs(self.uy)
        return self.hd * ax + self.hw * ay, self.hd * ay + self.hw * ax

    def corners(self):
        wx, wy = -self.uy, self.ux
        return [(self.cx + self.ux * self.hd * a + wx * self.hw * b,
                 self.cy + self.uy * self.hd * a + wy * self.hw * b)
                for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def footprint(name, x, y, facing=None):
    """The Shape piece `name` covers standing at (x, y) facing `facing`."""
    hw, hd = FOOTPRINT.get(name, FOOTPRINT_DEFAULT)
    if facing is None:
        return Shape(name, x, y, r=max(hw, hd))
    fx, fy = float(facing[0]), float(facing[1])
    fl = math.hypot(fx, fy) or 1.0
    return Shape(name, x, y, fx / fl, fy / fl, hw, hd)


def keepout_box(x, y, nx, ny, half_w, depth, back=0.2, opening_hw=None):
    """A doorway's keep-out: `half_w` either side of the door point along its
    wall, from `back` behind the wall line to `depth` into the room along the
    inward normal (nx, ny). `opening_hw` (the opening's own half width) also
    keeps the OPENING itself, which is all a wall fitting must stay out of: a
    sconce may hang beside a door, never across it."""
    nl = math.hypot(nx, ny) or 1.0
    nx, ny = nx / nl, ny / nl
    mid = (depth - back) / 2.0
    k = Shape("doorway", x + nx * mid, y + ny * mid, nx, ny, half_w, (depth + back) / 2.0)
    ohw = half_w if opening_hw is None else opening_hw
    k.opening = Shape("doorway", x + nx * 0.1, y + ny * 0.1, nx, ny, ohw, 0.3)
    return k


def door_blocks(s, k, tol=FIT_TOL):
    """True when piece Shape `s` stands in doorway keep-out `k`. What hangs
    from the ceiling never does; what hangs ON a wall (a sconce, a torch, the
    shackles) only when it is across the opening itself."""
    if s.name in CEILING_HUNG:
        return False
    if s.name in _WALL_HUNG or s.name in FLAT_PIECES:
        k = k.opening or k
    return penetration(s, k) > tol


def _proj(s, ax, ay):
    """Half the length of Shape s projected on unit axis (ax, ay)."""
    if s.r is not None:
        return s.r
    wx, wy = -s.uy, s.ux
    return s.hd * abs(s.ux * ax + s.uy * ay) + s.hw * abs(wx * ax + wy * ay)


def penetration(a, b):
    """How deep Shapes a and b overlap (> 0), or how far apart they stand
    along the best separating axis (<= 0)."""
    dx, dy = b.cx - a.cx, b.cy - a.cy
    if a.r is not None and b.r is not None:
        return a.r + b.r - math.hypot(dx, dy)
    if a.r is not None or b.r is not None:
        box, disc = (b, a) if a.r is not None else (a, b)
        px, py = disc.cx - box.cx, disc.cy - box.cy
        wx, wy = -box.uy, box.ux
        along = px * box.ux + py * box.uy
        across = px * wx + py * wy
        ex, ey = abs(along) - box.hd, abs(across) - box.hw
        if ex <= 0 and ey <= 0:          # the disc's centre is in the box
            return disc.r - max(ex, ey)
        return disc.r - math.hypot(max(ex, 0.0), max(ey, 0.0))
    best = _INF
    for ax, ay in ((a.ux, a.uy), (-a.uy, a.ux), (b.ux, b.uy), (-b.uy, b.ux)):
        o = _proj(a, ax, ay) + _proj(b, ax, ay) - abs(dx * ax + dy * ay)
        if o < best:
            best = o
    return best


def overlap_allowance(name_a, name_b):
    """How deep two named pieces may overlap: the designed co-locations (see
    THE FOOTPRINT LAW above) and nothing else."""
    if name_a in CEILING_HUNG or name_b in CEILING_HUNG:
        return _INF
    if frozenset((name_a, name_b)) in _EXEMPT_PAIRS:
        return _INF
    if (name_a in _WALL_HUNG and name_b not in TALL_PIECES) or \
            (name_b in _WALL_HUNG and name_a not in TALL_PIECES):
        return _INF
    if (name_a in _SEATS and name_b in _BOARDS) or (name_b in _SEATS and name_a in _BOARDS):
        return _TUCK
    if ("Trundle Bed" in (name_a, name_b)) and (name_a in _BEDSTEADS or name_b in _BEDSTEADS):
        return _TUCK
    return FIT_TOL


def pair_allowance(a, b):
    """Shape-aware allowance: a faced seat may tuck under a board only when facing toward it."""
    base = overlap_allowance(a.name, b.name)
    if base == _TUCK and ((a.name in _SEATS and b.name in _BOARDS) or (b.name in _SEATS and a.name in _BOARDS)):
        seat, board = (a, b) if a.name in _SEATS else (b, a)
        if seat.r is None and (board.cx - seat.cx) * seat.ux + (board.cy - seat.cy) * seat.uy <= 0.0:
            return FIT_TOL
    return base


def bounds_for(name, rect):
    """The bounds piece `name` is held to in `rect`: the inner wall faces
    (inner_bounds), or for a FLAT piece the room's outline."""
    if name in FLAT_PIECES:
        return tuple(float(v) for v in rect)
    return inner_bounds(rect)


def inner_bounds(rect):
    """The room's inner wall faces (x1, y1, x2, y2): every side BASE_INNER
    plus its WallRect inset in from the outline."""
    x1, y1, x2, y2 = rect
    return (x1 + BASE_INNER + side_inset(rect, "W"), y1 + BASE_INNER + side_inset(rect, "S"),
            x2 - BASE_INNER - side_inset(rect, "E"), y2 - BASE_INNER - side_inset(rect, "N"))


def inside(shape, bounds, tol=FIT_TOL):
    """The footprint stands within `bounds` (inner_bounds). A wall fitting's
    point is ON the wall's face and its bracket reaches into the room, so
    only its point is held to the room."""
    if shape.name in _WALL_HUNG:
        ex, ey = 0.0, 0.0
    else:
        ex, ey = shape.extent()
    x1, y1, x2, y2 = bounds
    return (shape.cx - ex >= x1 - tol and shape.cx + ex <= x2 + tol
            and shape.cy - ey >= y1 - tol and shape.cy + ey <= y2 + tol)


def keepouts_from_avoid(avoid, radius=0.9):
    """Bare doorway points (x, y[, clear_r]) as keep-outs, for a caller that
    has no door geometry: a disc of the door's clear radius (the footprint
    is still tested against it, never the piece's centre)."""
    return [Shape("doorway", ax, ay, r=cr) for ax, ay, cr in _avoid_pts(avoid, radius)]


class Fitter:
    """One room's furnishing ledger: its rect (the furnishers' frame, a
    WallRect carrying its wall insets), its doorways' keep-outs in the same
    frame, and every piece placed in it so far. Every furnisher asks `fits`
    and records with `add`, so nothing stands in a doorway, through a wall or
    on top of another piece (bar THE FOOTPRINT LAW's designed co-locations).

    `skipped` and `trimmed` collect what the room could not hold or held
    smaller, for the one line castle_plan prints per room. `shed` (a list,
    or None) records, for a measurement, how far each shed piece ended up
    from its group. Geometry only — no rng."""

    def __init__(self, rect, keepouts=(), placed=None):
        self.rect = rect
        self.bounds = inner_bounds(rect)
        self.rect_bounds = tuple(float(v) for v in rect)
        self.keepouts = list(keepouts)
        self.placed = [] if placed is None else placed     # [Shape]
        self.skipped = []
        self.trimmed = []
        self.bed_wall = None
        self.shed = None
        self.label = None

    # -- the test ---------------------------------------------------------
    def clear_of(self, s, others):
        for o in others:
            if penetration(s, o) > pair_allowance(s, o):
                return False
        return True

    def ok(self, s, extra=()):
        """Shape s stands inside, out of every doorway and clear of every
        placed piece and of `extra` (its own group, so far)."""
        if not inside(s, self.rect_bounds if s.name in FLAT_PIECES else self.bounds, tol=1e-6):
            return False
        for k in self.keepouts:
            if door_blocks(s, k):
                return False
        return self.clear_of(s, self.placed) and self.clear_of(s, extra)

    def fits(self, name, x, y, facing=None, extra=()):
        return self.ok(footprint(name, x, y, facing), extra)

    def add(self, name, x, y, facing=None):
        s = footprint(name, x, y, facing)
        self.placed.append(s)
        return s

    def group_fits(self, items, ox=0.0, oy=0.0):
        acc = []
        for name, x, y, fc in items:
            s = footprint(name, x + ox, y + oy, fc)
            if not self.ok(s, acc):
                return False
            acc.append(s)
        return True

    # -- moving a group ----------------------------------------------------
    def shift(self, items, axis="x", step=0.35, rings=20):
        """The SMALLEST rigid offset that stands a whole group of pieces
        (name, x, y, facing) where it fits. When the group already fits the
        offset is (0, 0) — a room whose doors and walls leave its furniture
        alone is laid out exactly as its formula says. Otherwise the search
        grows outward in steps: along `axis` first (a board slides down its
        own room), then across, then the diagonals. Every candidate is the
        whole group's footprints tested by `fits` — containment included, so
        a group that overhangs a wall or a doorway at (0, 0) must move in, or
        the caller shrinks it. Returns (ox, oy, ok)."""
        items = [it for it in items if it]
        if not items:
            return 0.0, 0.0, True
        base_shapes = []
        for name, x, y, fc in items:
            s = footprint(name, x, y, fc)
            if not self.clear_of(s, base_shapes):
                return 0.0, 0.0, False
            base_shapes.append(s)
        fits_at = lambda ox, oy: all(self.ok(Shape(s0.name, s0.cx + ox, s0.cy + oy, s0.ux, s0.uy, s0.hw, s0.hd, s0.r)) for s0 in base_shapes)
        if fits_at(0.0, 0.0):
            return 0.0, 0.0, True
        x1, y1, x2, y2 = self.rect
        # The lattice is scaled to the room: a 1.8 m wall-walk stub whose one
        # clear sliver is 0.3 m wide is missed by a 0.35 m step.
        step = max(0.12, min(step, 0.1 * min(x2 - x1, y2 - y1)))
        prim, sec = ((1.0, 0.0), (0.0, 1.0)) if axis == "x" else ((0.0, 1.0), (1.0, 0.0))
        r2 = math.sqrt(0.5)
        dirs = [prim, (-prim[0], -prim[1]), sec, (-sec[0], -sec[1]),
                (r2, r2), (-r2, r2), (r2, -r2), (-r2, -r2)]
        # a group cannot travel further than the room is long
        reach = max(x2 - x1, y2 - y1)
        for k in range(1, rings + 1):
            if step * k > reach:
                break
            for dx, dy in dirs:
                ox, oy = dx * step * k, dy * step * k
                if fits_at(ox, oy):
                    return ox, oy, True
        return 0.0, 0.0, False

    def near(self, item, group, ox=0.0, oy=0.0):
        """Where a piece SHED from its group may stand: at its own place in
        the group (moved by the group's offset), else the nearest spot a
        quarter metre lattice finds around it — and only if its footprint
        stays within SHED_REACH of the group's own. Returns (x, y) or None."""
        name, x, y, fc = item
        x, y = x + ox, y + oy
        step = 0.15
        cands = [(0.0, 0.0)]
        r2 = math.sqrt(0.5)
        for k in range(1, int(SHED_REACH / step) + 1):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (r2, r2), (-r2, r2), (r2, -r2), (-r2, -r2)):
                cands.append((dx * step * k, dy * step * k))
        for dx, dy in cands:
            s = footprint(name, x + dx, y + dy, fc)
            if not self.ok(s):
                continue
            gap = min((max(0.0, -penetration(s, g)) for g in group), default=0.0)
            if gap <= SHED_REACH:
                if self.shed is not None:
                    self.shed.append((self.label, name, gap))
                return x + dx, y + dy
        return None

    # -- against a wall ----------------------------------------------------
    def wall_spot(self, name, sides, t, off=None, facing=None, extra_off=0.0):
        """The first spot along `sides` — tried in order, each slid along its
        wall (_t_ladder) — where piece `name`, its back flush to the wall
        (WALL_CLEAR + its wall_depth + `extra_off` off the wall), fits.
        Returns (rx, ry, facing, ok); when no listed wall has room ok is
        False and the spot is the first wall's own, unslid."""
        if off is None:
            off = WALL_CLEAR + wall_depth(name) + extra_off
        sides = list(sides) or ["N"]
        first = None
        for side in sides:
            for tc in _t_ladder(self.rect, side, t):
                rx, ry, face = _wall_spot(self.rect, side, tc, off)
                fc = facing or face
                if self.fits(name, rx, ry, fc):
                    return rx, ry, fc, True
                if first is None:
                    first = (rx, ry, fc)
        return first[0], first[1], first[2], False


def _fitter(rect, avoid, fit, radius=0.9):
    return fit if fit is not None else Fitter(rect, keepouts_from_avoid(avoid, radius))


def wall_spot_clear(rect, sides, t, off, avoid, radius=0.9, name="Chest", fit=None):
    """First spot along `sides` where piece `name` fits (Fitter.wall_spot).
    Returns (rx, ry, facing, ok)."""
    return _fitter(rect, avoid, fit, radius).wall_spot(name, sides, t, off=off)


def shift_group(rect, items, avoid=(), axis="x", step=0.35, rings=20, radius=0.9,
                fit=None):
    """The smallest rigid offset that stands a group of pieces — (name, x, y,
    facing) — where every footprint fits (Fitter.shift). Returns (ox, oy, ok)."""
    return _fitter(rect, avoid, fit, radius).shift(items, axis=axis, step=step, rings=rings)


# How far inboard a bed row reaches: a dorm's second row stands 2.4 m off the
# wall and the cot itself is another ~0.9 deep.
BED_REACH = 3.3


def _doors_reaching(rect, side, pts, reach):
    """Doorways whose keep-clear circle touches the band of floor a row of
    furniture along `side` would occupy."""
    x1, y1, x2, y2 = rect
    n = 0
    for ax, ay, cr in pts:
        if side == "N":
            depth, along, lo, hi = y2 - ay, ax, x1, x2
        elif side == "S":
            depth, along, lo, hi = ay - y1, ax, x1, x2
        elif side == "W":
            depth, along, lo, hi = ax - x1, ay, y1, y2
        else:
            depth, along, lo, hi = x2 - ax, ay, y1, y2
        if -cr <= depth <= reach + cr and lo - cr <= along <= hi + cr:
            n += 1
    return n


def _keepouts_reaching(fit, side, reach):
    """Doorway keep-outs that reach the band of floor `reach` deep along wall
    `side` — the Fitter's own measure of a door wall."""
    x1, y1, x2, y2 = fit.bounds
    band = {"N": (x1, y2 - reach, x2, y2), "S": (x1, y1, x2, y1 + reach),
            "W": (x1, y1, x1 + reach, y2), "E": (x2 - reach, y1, x2, y2)}[side]
    bx1, by1, bx2, by2 = band
    probe = Shape("band", (bx1 + bx2) / 2, (by1 + by2) / 2, 0.0, 1.0,
                  (bx2 - bx1) / 2, (by2 - by1) / 2)
    return sum(1 for k in fit.keepouts if penetration(probe, k) > 0.0)


def doors_on_wall(rect, side, avoid, depth=1.0, radius=1.0):
    """Doorways seated ON wall `side`: within `depth` of its line and inside
    its span. A hall's screens passage is at the short wall carrying the MOST
    of them, which is the only thing that ever flips an end-anchored layout
    end for end — and only when one end strictly beats the other, so a room
    whose ends are equal (or doorless) keeps the arrangement it has today."""
    x1, y1, x2, y2 = rect
    n = 0
    for ax, ay, cr in _avoid_pts(avoid, radius):
        if side == "N":
            d, along, lo, hi = abs(y2 - ay), ax, x1, x2
        elif side == "S":
            d, along, lo, hi = abs(ay - y1), ax, x1, x2
        elif side == "W":
            d, along, lo, hi = abs(ax - x1), ay, y1, y2
        else:
            d, along, lo, hi = abs(x2 - ax), ay, y1, y2
        if d <= depth and lo - 0.2 <= along <= hi + 0.2:
            n += 1
    return n


def bed_wall(rect, outer="N", avoid=()):
    """The wall a chamber's beds take, by door count alone: the side with the
    FEWEST doorways reaching it, `outer` preferred on a tie. (bed_positions
    now ranks walls by how many of its beds actually FIT on each — this is
    only the fallback for a caller with no Fitter.)

    `outer` names the building perimeter and the docstring below has always
    called it "never a door wall". Under the castle grammar that is no longer
    true — a range's outer face is often the COURT face and carries the room's
    own door — so the cots were laid straight across the doorways. Chosen from
    geometry alone: no rng draw, so no later roll shifts."""
    pts = _avoid_pts(avoid, 1.0)
    if outer not in SIDES:
        outer = "N"
    order = [outer] + [s for s in SIDES if s != outer]
    best, best_n = order[0], None
    for s in order:
        n = _doors_reaching(rect, s, pts, BED_REACH)
        if best_n is None or n < best_n:
            best, best_n = s, n
    return best


def _bed_slots(kind, flat, rect):
    """Each bed's nominal (asset, wall-relative t, extra offset off the wall)
    — the layout every chamber has always had: beds evenly along the bed
    wall, trundles at their feet. (A common room — a dorm, a barracks, a
    guard room, a hall — is laid by _row_beds instead.)"""
    out = []
    primaries = [a for a in flat if a != "Trundle Bed"]
    trundles = [a for a in flat if a == "Trundle Bed"]
    for i, asset in enumerate(primaries):
        out.append((asset, (i + 1) / (len(primaries) + 1), 0.0))
    for i, asset in enumerate(trundles):
        out.append((asset, (i + 1) / (len(trundles) + 1), 1.9))
    return out


# THE BEDS STAND AGAINST THE WALLS (user, 11-05 A/B review: "those bunks in
# the middle of the room are a bit odd", "a scattered roll up bed"). Every
# bed is laid with its head to a wall, in rows along the walls, the floor
# between the rows kept as the room's walkway; no bed is ever laid a bed's
# length inboard (the old dorm's second row and the packer's inner rings
# were exactly the bunks the user saw standing in the middle of the floor).
# A room whose walls will not take all its beds takes fewer: the beds it
# cannot stand are named (Fitter.skipped) and THE SLEEPERS FIT moves their
# sleepers on, to the next dorm or a pallet row in the hall.
ROW_KINDS = frozenset({"servant_dorm", "common", "common_row"})
# "common_row": a common room laid in ONE row along one of its long walls and
# nowhere else (a guard room whose table and chair must keep the floor:
# castle_plan._lay_guard_room); the beds that row cannot take are not laid.
_ROW_BED_NAMES = frozenset({"Bunk Bed", "Cot", "Straw Pallet", "Bed", "Trundle Bed"})
ROW_GAP = 0.3          # between two beds side by side in a row
AISLE = 0.6            # the walkway between two rows that face each other


def bed_walk_ok(s, beds_laid):
    """True when bed `s` keeps the walkway law against every bed in
    `beds_laid`: ROW_GAP beside a bed of its own row, an AISLE between it
    and a row facing it across the room, and an AISLE clear of a row on a
    wall at right angles."""
    for o in beds_laid:
        if abs(s.ux - o.ux) < 1e-6 and abs(s.uy - o.uy) < 1e-6:
            wx, wy = -s.uy, s.ux
            along_dist = abs((s.cx - o.cx) * wx + (s.cy - o.cy) * wy)
            depth_dist = abs((s.cx - o.cx) * s.ux + (s.cy - o.cy) * s.uy)
            if depth_dist < 0.5:
                if along_dist - (s.hw + o.hw) < ROW_GAP - 1e-6:
                    return False
            elif depth_dist - (s.hd + o.hd) < AISLE - 1e-6:
                return False
        elif s.ux * o.ux + s.uy * o.uy < -0.5:
            depth_dist = abs((s.cx - o.cx) * s.ux + (s.cy - o.cy) * s.uy)
            if depth_dist - (s.hd + o.hd) < AISLE - 1e-6:
                return False
        elif -penetration(s, o) < AISLE - 1e-6:
            return False
    return True


def _row_runs(trial, side, big, beds_laid):
    """The stretches of wall `side` along which bed `big` (the row's widest)
    can stand head to the wall: [(s_from, s_to)] in metres along the wall,
    every sample in a stretch clear of the room's doorways, its furniture and
    the walkway law. (Sampled every 5 cm, a long hall's wall every 1/160th.)"""
    x1, y1, x2, y2 = trial.rect
    span = (x2 - x1) if side in ("N", "S") else (y2 - y1)
    if span <= 0.0:
        return [], span
    step = max(0.05, span / 160.0)
    off = WALL_CLEAR + wall_depth(big)
    runs = []
    cur = None
    n = int(span / step) + 1
    for i in range(n + 1):
        s = min(span, i * step)
        rx, ry, face = _wall_spot(trial.rect, side, s / span, off)
        shp = footprint(big, rx, ry, face)
        ok = trial.ok(shp) and bed_walk_ok(shp, beds_laid)
        if ok:
            cur = [s, s] if cur is None else [cur[0], s]
        elif cur is not None:
            runs.append(tuple(cur))
            cur = None
    if cur is not None:
        runs.append(tuple(cur))
    return runs, span


def _lay_row(trial, side, items, beds_laid):
    """Stand `items` (bed asset names) in ONE tidy row along wall `side`:
    head to the wall, evenly pitched (the widest bed plus ROW_GAP), the row
    centred in the longest clear stretch of the wall, a second stretch taking
    what the first cannot. Returns [(asset, x, y, facing)] for the beds laid,
    in order; the rest are left for another wall."""
    if not items:
        return []
    big = max(items, key=lambda a: FOOTPRINT.get(a, FOOTPRINT_DEFAULT))
    hw = FOOTPRINT.get(big, FOOTPRINT_DEFAULT)[0]
    pitch = 2 * hw + ROW_GAP
    runs, span = _row_runs(trial, side, big, beds_laid)
    if not runs:
        return []
    runs.sort(key=lambda r: (-(r[1] - r[0]), r[0]))
    out = []
    left = list(items)
    for a, b in runs:
        if not left:
            break
        cap = int((b - a) / pitch + 1e-6) + 1
        k = min(cap, len(left))
        start = (a + b) / 2.0 - (k - 1) * pitch / 2.0
        for j in range(k):
            asset = left[0]
            s = start + j * pitch
            rx, ry, face = _wall_spot(trial.rect, side, s / span,
                                      WALL_CLEAR + wall_depth(asset))
            shp = footprint(asset, rx, ry, face)
            if not (trial.ok(shp) and bed_walk_ok(shp, beds_laid)):
                continue
            beds_laid.append(trial.add(asset, rx, ry, face))
            out.append((asset, rx, ry, face))
            left.pop(0)
    return out


def _row_beds(fit, flat, order, balance=True, prior=(), one_wall=False):
    """A COMMON ROOM's beds (a dorm, a barracks, a guard room, a hall's
    pallets): rows along the walls with the walkway down the middle. With
    `balance` (bunks and cots) the bed wall's row takes half the beds and the
    wall facing it the other half (or the bed wall all of them, when that
    leaves fewer to lose); without it (a row of pallets) the bed wall takes
    all it can, so the pallets lie in ONE row. What neither holds goes along
    the end walls; what no wall holds is not laid. Every wall is tried as
    the bed wall: the most beds laid, then the more even rows (or the longer
    single row), then the most beds on the bed wall, then the fewest doorways
    reaching it, then `outer`. `prior`: beds already standing in the room
    (their Shapes), which the walkway law keeps clear of. `one_wall`: the
    bed wall's row only, never the facing or the end walls. Returns (wall,
    [(asset, x, y, facing) | None] in the order of `flat`)."""
    n = len(flat)
    best = None
    splits = sorted({(n + 1) // 2, n}) if balance else [n]
    for i, wall in enumerate(order):
        opp = SIDE_OPP[wall]
        ends = [s for s in wall_order(wall) if s not in (wall, opp)]
        for n_a in splits:
            trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
            beds_laid = list(prior)
            queue = list(range(n))
            got = {}

            def take(side, k):
                idx = queue[:k]
                laid = _lay_row(trial, side, [flat[j] for j in idx], beds_laid)
                for j, p in zip(idx, laid):
                    got[j] = p
                    queue.remove(j)
                return len(laid)

            on_a = take(wall, n_a)
            on_b = 0
            if not one_wall:
                on_b = take(opp, len(queue))
                for side in ends:
                    take(side, len(queue))
                if queue:
                    on_a += take(wall, len(queue))   # what the far rows left
            laid = [got.get(j) for j in range(n)]
            n_laid = sum(1 for p in laid if p is not None)
            even = (-abs(on_a - on_b) if on_b else -n) if balance else on_a
            score = (n_laid, even, on_a,
                     -_keepouts_reaching(fit, wall, BED_REACH), -i)
            if best is None or score > best[0]:
                best = (score, wall, laid)
        if best[0][0] == n and (best[0][1] >= -1 if balance else best[0][1] == n):
            break
    return best[1], best[2]


def bed_positions(kind, rect, beds, outer="N", avoid=(), fit=None):
    """Lay a room's beds. rect=(x1,y1,x2,y2) local frame. Yields (asset_name,
    rx, ry, facing) — facing is the wall's inward normal: every bed stands
    with its head to a wall (THE BEDS STAND AGAINST THE WALLS, above).

    A COMMON ROOM (`kind` in ROW_KINDS: a dorm, a barracks, a guard room, a
    hall's pallets) is laid in rows (_row_beds). A CHAMBER lays its beds
    evenly along its BED WALL, trundles at their feet: the bed wall is the
    one on which the most of the room's beds FIT, the fewest doorways
    reaching it breaking a tie and `outer` (the building perimeter) the next;
    a bed that will not fit at its place slides along the wall, then takes
    the opposite wall, then the other two, and a room that cannot hold its
    beds so is packed (each wall's row filled end to end). Every bed is its
    whole FOOTPRINT, tested by the room's Fitter (`fit`; built from `avoid`'s
    doorway points when none is given). A bed that cannot clear a doorway
    is OMITTED, never laid across it or in the middle of the floor:
    sleep_assign's shortfall maths takes fewer beds, a blocked door takes
    the room."""
    out = []
    flat = []
    for asset, n in beds:
        flat.extend([asset] * n)
    if not flat:
        return out
    fit = _fitter(rect, avoid, fit, 1.0)
    if outer not in SIDES:
        outer = "N"
    order = [outer] + [s for s in SIDES if s != outer]

    if kind in ROW_KINDS:
        # The bunks and cots first, in balanced rows either side of the
        # walkway; then the room's pallets in a row of their own, never
        # one dropped on each wall.
        prior = []
        frames = [f for f in fit.placed if f.name in _ROW_BED_NAMES and f.r is None]
        groups = [[a for a in flat if a != "Straw Pallet"],
                  [a for a in flat if a == "Straw Pallet"]]
        for gi, group in enumerate(groups):
            if not group:
                continue
            one_row = kind == "common_row" and gi == 0
            g_order = order
            if one_row:
                # one LONG wall: only the room's two long walls are tried
                longs = ("N", "S") if (rect[2] - rect[0]) >= (rect[3] - rect[1]) else ("E", "W")
                g_order = [s for s in order if s in longs]
            wall, laid = _row_beds(fit, group, g_order, balance=(gi == 0 and not one_row),
                                   prior=frames + prior, one_wall=one_row)
            if fit.bed_wall is None or gi == 0:
                fit.bed_wall = wall
            for asset, p in zip(group, laid):
                if p is None:
                    fit.skipped.append(asset)
                    continue
                prior.append(fit.add(*p))
                out.append(p)
        return out

    slots = _bed_slots(kind, flat, rect)

    def lay(wall, trial):
        laid = []
        for asset, t, extra in slots:
            rx, ry, face, ok = trial.wall_spot(asset, [wall], t, extra_off=extra)
            if not ok and extra > 0.0:
                # a trundle that has no room at its bed's foot stands against
                # the opposite wall instead
                rx, ry, face, ok = trial.wall_spot(asset, [SIDE_OPP[wall]], t)
            if not ok:
                rx, ry, face, ok = trial.wall_spot(asset, wall_order(wall)[1:], t)
            if ok:
                trial.add(asset, rx, ry, face)
                laid.append((asset, rx, ry, face))
            else:
                laid.append(None)
        return laid

    # A chamber whose beds will not all stand at their even spacing (a
    # children's chamber of four beds) is PACKED instead: a row along the bed
    # wall, then the opposite wall, then the other two, each row filled end
    # to end with ROW_GAP between beds — against the walls only.
    def pack(wall, trial):
        laid = []
        beds_laid = []
        cursor = {}
        for asset, _t, _e in slots:
            hw_ = FOOTPRINT.get(asset, FOOTPRINT_DEFAULT)[0]
            got = None
            for side in wall_order(wall):
                x1, y1, x2, y2 = trial.rect
                span = (x2 - x1) if side in ("N", "S") else (y2 - y1)
                s = cursor[side] + hw_ if side in cursor else 0.0
                while s <= span:
                    rx, ry, face = _wall_spot(trial.rect, side, s / span,
                                              WALL_CLEAR + wall_depth(asset))
                    shp = footprint(asset, rx, ry, face)
                    if trial.ok(shp) and bed_walk_ok(shp, beds_laid):
                        got = (asset, rx, ry, face)
                        cursor[side] = s + hw_ + ROW_GAP
                        break
                    s += 0.05
                else:
                    cursor[side] = span + 1.0
                if got:
                    break
            if got:
                beds_laid.append(trial.add(*got))
            laid.append(got)
        return laid

    best = None
    for i, wall in enumerate(order):
        for packed in (False, True):
            trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
            laid = (pack if packed else lay)(wall, trial)
            n_laid = sum(1 for p in laid if p is not None)
            # all beds, then the room's own layout over a packed one, then
            # beds on their own wall, then fewest doors, then `outer`
            on_wall = sum(1 for p in laid if p is not None and tuple(p[3]) == INWARD[wall])
            score = (n_laid, 0 if packed else 1, on_wall,
                     -_keepouts_reaching(fit, wall, BED_REACH), -i)
            if best is None or score > best[0]:
                best = (score, wall, laid)
            if n_laid == len(slots):
                break
    _, wall, laid = best
    fit.bed_wall = wall
    for (asset, _t, _e), p in zip(slots, laid):
        if p is None:
            fit.skipped.append(asset)
            continue
        fit.add(*p)
        out.append(p)
    return out


def extend_row(fit, asset, beds_laid):
    """Where ONE more `asset` stands in a common room that already has beds:
    beside a bed of the room's own rows, at the row's pitch, head to the same
    wall — so a pallet added for a guest's man lengthens the row instead of
    landing wherever the floor is free. (x, y, facing) or None."""
    hw = FOOTPRINT.get(asset, FOOTPRINT_DEFAULT)[0]
    for o in beds_laid:
        if o.r is not None:
            continue
        pitch = max(hw, o.hw) * 2 + ROW_GAP
        wx, wy = -o.uy, o.ux
        # the bed's head is at the wall: stand the new one at the same depth
        back = o.hd - FOOTPRINT.get(asset, FOOTPRINT_DEFAULT)[1]
        bx, by = o.cx - o.ux * back, o.cy - o.uy * back
        for sgn in (1.0, -1.0):
            x, y = bx + wx * pitch * sgn, by + wy * pitch * sgn
            shp = footprint(asset, x, y, (o.ux, o.uy))
            if fit.ok(shp) and bed_walk_ok(shp, beds_laid):
                return x, y, (o.ux, o.uy)
    return None


# THE ROLLS ARE PUT AWAY (user, 11-05: "Can we not put them in a pile on a
# shelf unit or something? I just doubt they would've been left scattered
# during the day"). A room laying two or more straw pallets stands ONE Roll
# Rack against a wall: by day the client stacks the room's rolled pallets on
# its shelves (InteriorTier placePallets), by night they are laid out in their
# rows as ever and the rack stands empty. It is the room's last claim: it
# never takes a bed's, a table's or a doorway's floor, it keeps an AISLE
# (ROW_GAP at a pinch) from every bed so the rows' walkway stays whole, and
# the floor in front of it (RACK_REACH) stays clear to reach the shelves.
# A room where no wall takes it gets none; the client stacks the rolls in
# one neat pile there instead.
ROLL_RACK = "Roll Rack"
ROLL_RACK_MIN = 2       # one pallet keeps its roll at its own wall
RACK_REACH = 0.6
# the rolls one rack holds (InteriorTier ROLL_RACK_SLOTS: three to a shelf on
# four boards, two more on top). A room of more stands a second rack, and so
# on (racks_wanted); the client piles any its racks cannot take in one neat
# stack, never loose at their walls.
ROLL_RACK_SLOTS = 14


def racks_wanted(n_pallets):
    """The Roll Racks a room laying `n_pallets` straw pallets stands."""
    if n_pallets < ROLL_RACK_MIN:
        return 0
    return -(-int(n_pallets) // ROLL_RACK_SLOTS)


def rack_spot(fit):
    """Where room `fit`'s Roll Rack stands: (x, y, facing) against a wall,
    as near the room's pallets as the floor allows, or None (fewer than
    ROLL_RACK_MIN pallets laid, or no wall has room). Geometry only — not
    one rng draw — and it does NOT add the rack to `fit`."""
    pallets = [s for s in fit.placed if s.name == "Straw Pallet" and s.r is None]
    if len(pallets) < ROLL_RACK_MIN:
        return None
    beds = [s for s in fit.placed if s.name in _ROW_BED_NAMES]
    cx = sum(s.cx for s in pallets) / len(pallets)
    cy = sum(s.cy for s in pallets) / len(pallets)
    x1, y1, x2, y2 = fit.rect
    off = WALL_CLEAR + wall_depth(ROLL_RACK)
    hd = FOOTPRINT[ROLL_RACK][1]
    for clear in (AISLE, ROW_GAP):
        best = None
        for side in SIDES:
            span = (x2 - x1) if side in ("N", "S") else (y2 - y1)
            n = max(1, int(span / 0.1))
            for i in range(n + 1):
                rx, ry, face = _wall_spot(fit.rect, side, i / n, off)
                s = footprint(ROLL_RACK, rx, ry, face)
                if not fit.ok(s):
                    continue
                if any(-penetration(s, b) < clear - 1e-6 for b in beds):
                    continue
                # the floor in front of the shelves: clear of every piece
                reach = Shape("reach", rx + face[0] * (hd + RACK_REACH / 2),
                              ry + face[1] * (hd + RACK_REACH / 2), face[0], face[1],
                              FOOTPRINT[ROLL_RACK][0], RACK_REACH / 2)
                if any(penetration(reach, o) > FIT_TOL for o in fit.placed
                       if o.name not in CEILING_HUNG and o.name not in _WALL_HUNG):
                    continue
                d = math.hypot(rx - cx, ry - cy)
                if best is None or d < best[0] - 1e-9:
                    best = (d, rx, ry, face)
        if best is not None:
            return best[1], best[2], best[3]
    return None


def cradle_positions(rect, count, outer="N", avoid=(), fit=None):
    """Cradles for the babes in arms of a chamber. They stand against the wall
    OPPOSITE the bed wall, so a cradle never crowds the bedstead it belongs
    beside and never counts as a place to sleep. Yields (rx, ry, facing).
    The bed wall is the one bed_positions chose (the Fitter remembers it), so
    the two stay opposite even when the doors push the beds off `outer`; if
    the opposite wall has no room the cradle takes another wall, and a cradle
    no wall can hold is left out (named in the room's line) rather than stood
    in a doorway or on a bed."""
    out = []
    if count <= 0:
        return out
    fit = _fitter(rect, avoid, fit)
    bw = fit.bed_wall or bed_wall(rect, outer, avoid)
    inner = SIDE_OPP.get(bw, "S")
    for i in range(count):
        t = (i + 1) / (count + 1)
        rx, ry, face, ok = fit.wall_spot("Cradle", wall_order(inner), t)
        if not ok:
            fit.skipped.append("Cradle")
            continue
        fit.add("Cradle", rx, ry, face)
        out.append((rx, ry, face))
    return out


def chamber_decor(kind, rect, fancy, rng, sides=("W", "E"), avoid=(), fit=None):
    """A few kind-appropriate pieces along safe walls (enfilade chambers
    restrict `sides` to their outer wall). Yields (asset, rx, ry, facing).
    Each piece is its footprint in the room's Fitter: it slides along its own
    wall, then tries the other listed walls, clear of the doorways AND of the
    beds and cradles already laid; one that fits nowhere is dropped (and
    named) — decor is optional, passage is not."""
    out = []
    sides = list(sides) or ["W"]
    fit = _fitter(rect, avoid, fit, 0.85)

    def put(asset, t, i=0):
        i = i % len(sides)
        order = sides[i:] + sides[:i]
        # the listed walls first; then, rather than lose the piece, any other
        # wall it fits (every one of them now measured against the doorways)
        order = order + [s for s in SIDES if s not in order]
        rx, ry, face, ok = fit.wall_spot(asset, order, t)
        if ok:
            fit.add(asset, rx, ry, face)
            out.append((asset, rx, ry, face))
        else:
            fit.skipped.append(asset)

    # (Where a room has floor for only some of its pieces, the one it is FOR
    # is fitted first: a chamber's desk before its chest and its hanging.)
    if kind in ("lord_chamber", "canopy_chamber"):
        # A lord's chamber always has a desk — letters are written there
        # (letters epic M2); only the candle stand stays a nicety.
        put("Writing Desk", 0.72, 0)
        put("Chest", 0.22, 0)
        put("Tapestry", 0.42, 1)
        if fancy >= 2:
            put("Candle Stand", 0.82, 1)
    elif kind == "officer_chamber":
        put("Writing Desk", 0.3, 0)
        # Something to sit on at it. An officer's chamber had a desk and no
        # seat in the whole room, so "at his letters" could only ever mean
        # standing over them.
        put("Stool", 0.55, 1)
        put("Chest", 0.75, 1)
    elif kind == "lodging_chamber":
        # (the rng draws stay in their order: chest, then stool)
        t_chest = rng.uniform(0.25, 0.45)
        t_stool = rng.uniform(0.6, 0.8)
        # Courtiers, household knights and ladies-in-waiting sleep here, and
        # several of them hold offices that are nothing BUT correspondence.
        # They had a chest and a stool; the desk was the one thing missing
        # between them and a working chamber.
        if fancy >= 1:
            put("Writing Desk", 0.5, 0)
        put("Chest", t_chest, 0)
        put("Stool", t_stool, 1)
    elif kind == "guest_chamber":
        put("Chest", 0.35, 0)
        put("Candle Stand", 0.7, 1)
    elif kind == "servant_dorm":
        put("Chest", 0.5, 0)
    return out


# ---- light fittings (room-lighting epic, 2026-09-25) --------------------------
# The AssetPoint NAMES the lighting design places (plans/room-lighting-build.md
# section 4). Everything that weighs, schedules or draws a light finds it by a
# regex on this NAME (light_state, posture, the client's interiorProps), so a
# name here is a contract with every one of those readers.
CANDLE_STAND = "Candle Stand"
CANDELABRUM = "Candelabrum"
RUSHLIGHT = "Rushlight Holder"
WALL_SCONCE = "Wall Sconce"
TORCH_BRACKET = "Torch Bracket"
HANGING_LAMP = "Hanging Lamp"
SANCTUARY_LAMP = "Sanctuary Lamp"
LANTERN = "Lantern"
CRESSET = "Cresset"
BRAZIER = "Brazier"
LIGHT_FITTINGS = frozenset({CANDLE_STAND, CANDELABRUM, RUSHLIGHT, WALL_SCONCE,
                            TORCH_BRACKET, HANGING_LAMP, SANCTUARY_LAMP, LANTERN,
                            CRESSET, BRAZIER})
# Hung ON a wall at head height: the point is on the wall's inner face and the
# fitting faces into the room. Everything else stands on the floor.
WALL_MOUNTED = frozenset({WALL_SCONCE, TORCH_BRACKET, SANCTUARY_LAMP, LANTERN})
# A chamber's own candle, by the castle's wealth (castle_style "wealth"): the
# user, "you can favour more expensive lights in more rich places".
CHAMBER_CANDLE = {"rich": CANDELABRUM, "middling": CANDLE_STAND, "poor": RUSHLIGHT}
# Anything in a room that gives light, fittings and kept fires alike (what "a
# room with no light at all" means to the furnisher and to fittings_probe).
LIGHT_NAME_RE = re.compile(
    r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset|brazier"
    r"|hearth|fire ?pit|campfire|oven|forge|furnace", re.I)
# Half the plan footprint of a fitting (its clearance from other furniture).
FITTING_R = {CANDLE_STAND: 0.35, CANDELABRUM: 0.4, RUSHLIGHT: 0.2, WALL_SCONCE: 0.2,
             TORCH_BRACKET: 0.2, LANTERN: 0.2, SANCTUARY_LAMP: 0.25, CRESSET: 0.3,
             BRAZIER: 0.35, HANGING_LAMP: 0.25}

# (FOOTPRINT, the one footprint table, is at the top of this module.)
# Pieces that rise to a wall-mounted fitting's height (about 1.6-1.9 m) where
# they stand: a sconce may hang over a chest or a bench, never through a
# tester, a cupboard, a hanging or a hearth's hood.
TALL_PIECES = frozenset({
    "Lord's Bed", "Canopy Bed", "Bunk Bed", "Cupboard", "Shelf", "Weapon Rack",
    "Tapestry", "Banner", "Hearth", "Candle Stand", "Candelabrum", "Throne",
    "Horse", "Horse Stall", "Well Head", "Training Post", "Watch Post",
    "Prison Cell Door", "Hanging Lamp", "Hanging Herbs", "Idol Post", "Crate Stack",
    "Wall Sconce", "Torch Bracket", "Lantern", "Sanctuary Lamp", "Cresset",
    "Roll Rack",
})


def footprint_gap(px, py, piece):
    """How far point (px, py) stands outside a piece's footprint: `piece` is
    (name, x, y, facing|None) in one frame; 0 inside it. A faced piece is its
    FOOTPRINT rectangle turned to its facing (half-depth along the facing);
    an unfaced one a circle of its larger half."""
    name, x, y, facing = piece
    hw, hd = FOOTPRINT.get(name, FOOTPRINT_DEFAULT)
    dx, dy = px - x, py - y
    if facing is None:
        return max(0.0, math.hypot(dx, dy) - max(hw, hd))
    fx, fy = facing
    fl = math.hypot(fx, fy) or 1.0
    fx, fy = fx / fl, fy / fl
    along = dx * fx + dy * fy
    across = -dx * fy + dy * fx
    return math.hypot(max(0.0, abs(across) - hw), max(0.0, abs(along) - hd))
