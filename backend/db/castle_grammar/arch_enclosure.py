"""Archetype: enclosure (tiers 3, 4, 5).

A convex POLYGONAL court of 5-7 sides with a residential RANGE along every
edge and a big round DRUM tower on every vertex. The lowest edge is horizontal,
carrying the south-facing axis-aligned gate range.

Structure:
* POLYGONAL COURT:
  - Convex polygon of 5-7 sides (rolled; 5 most often at tier 3, 6-7 at tiers 4-5);
  - Chamfered by the chords of the corner drums (clip_court);
  - Courtyard room: key "courtyard", name "Courtyard", kind "courtyard", z 0, windows "none".
* CORNER DRUMS (a CHAMBER and its stair, not a stair the whole way up):
  - On every vertex: a wedge-cut drum tower (wedge_drum) covering the range ends;
  - Split by a line parallel to the COURT CHORD, 2.6 m out (_drum_parts): the
    court-side slab is the stair cell, key "drum{i}_{z}" as it always was, so
    every door and stair already hung on the drum still lands on it; the outer
    bulge is "drum{i}_room_{z}", a real chamber (armoury once at z0, lodgings
    and guest chambers above), dealt in section 8B after the ranges;
  - Stair cells chained with d.stairs vertically, kind "stairs";
  - The stair doored to the court at z0 and to the galleries on z1+; each
    chamber doored to its own stair and to every flanking range room it
    shares 0.9 m of straight wall with;
  - A drum too small to hold a chamber beside its stair stays a plain stair
    tower ("Corner Tower" / "Stair Tower"), as before.
  - BITE: about a third of the plain ROUND drums (crc32 f"{seed}:bite:{i}",
    no roll) stand INWARD of their vertex — geometry.keep_drum at scale 1.0,
    the great tower's shape at a corner drum's size — so two fifths of the
    circle is in the yard and the court ring is cut round it with
    subtract_poly, as it is round the keep. Only the vertices a keep could
    stand on (_keep_vertices): the gate range and the hall range's two
    drums keep their corners. A bite that starves a range of its last rooms
    or pinches the ring is dropped on the same draws.
  - SHAPE: ``style["tower_mix"]`` is "round", "square" (the square_towers
    variant) or "mixed". Mixed gives each vertex its own shape from
    ``crc32(f"{seed}:tower:{i}") % 3`` — a wedge_drum, a corner_square or a
    corner_octagon — each cut flush against the two range-end lines and the
    court chord. The mix itself is ``crc32(f"{seed}:tower_mix") % 100 < 30``:
    no roll, so no later draw moves. The keep and the arc's Turns are never
    asked.
* GATE RANGE (Edge 0, horizontal, south):
  - gate_passage (key "gate_passage", name "Gate Passage", kind "gate_passage", entrance at south-most wall);
  - porter_lodge (key "porter_lodge", name "Porter's Lodge", kind "porter_lodge");
  - guard_room (key "guard_room", name "Guard Room", kind "guard_room", garrison bunks);
  - gaol (key "gaol", name "Gaol", kind "gaol", locked gate door dc 15 off guard room);
  - barracks (key "barracks", name "Garrison Barracks", kind "barracks", garrison bunks).
* HALL RANGE (Edge H, opposite or next-to-opposite the gate):
  - great_hall (key "great_hall", name "Great Hall", kind "great_hall", >= 150 m^2, fancy=2);
  - screens (key "screens", name "Screens Passage", kind "mural_passage") at the low end;
  - doors: hall <-> screens, screens <-> courtyard, screens <-> drum_{(H+1)%n}_0.
* SERVICE RANGE (Edge S = (H+1)%n, starting at the screens drum):
  - buttery & pantry split across depth at the start of the range, both touching the drum;
  - kitchen (key "kitchen", name "Kitchen", kind "kitchen", fancy=1);
  - servery (key "servery", name "Servery", kind "servery");
  - larder (key "larder", name "Larder", kind "larder");
  - optional service rooms: still_room, dairy, bakehouse, brewhouse, laundry, servants_hall.
* LODGING RANGES (remaining edges on z0):
  - chapel (key "chapel", name "Chapel", kind "chapel");
  - wardrobe (key "wardrobe", name "Wardrobe", kind "wardrobe");
  - counting (key "counting", name "Counting House", kind "counting");
  - servant_dorm (key "servant_dorm", name "Servants' Dormitory", kind "servant_dorm");
  - armoury, mews (tiers 4-5);
  - paired lodging cells (4-6 m x depth).
* UPPER STOREYS (z1, and z2 if 3 storeys):
  - On z1: every range carries a gallery along the court side:
    * One lodging range carries a LONG GALLERY (kind "long_gallery", name "Long Gallery", 4 m deep);
    * All other ranges carry a 2.2 m gallery (kind "mural_passage", name "<Ordinal> Gallery");
    * Galleries door to the drums at both ends;
  - Chambers behind the gallery:
    * Over the Hall Range:
      - SOLAR (key "solar", name f"{lord}'s Solar", kind "family_chamber", fancy=2, privacy=3);
      - garderobe_solar (key "garderobe_solar", name "Garderobe", kind "garderobe");
      - COUNCIL HALL (key "council", name "The Council Hall", kind "council");
      - WAR ROOM (key "war_room", name "War Room", kind "war_room");
    * Over other ranges:
      - great_chamber, state_chamber, antechamber, library, nursery (when cradles > 0);
      - officers, family chambers, retainers' lodgings, guest chambers;
  - At s_pref 3: a third storey (z2) with galleries and extra chambers.
* UNDERCROFT (z -1):
  - Under the hall range: undercroft (key "undercroft", name "Undercroft") and wine_cellar
    (key "wine_cellar", name "Wine Cellar") reached via a stacked drum stair.
* BATTLEMENTS:
  - Waived with honest comment (enclosure curtain ranges have high pitched roofs;
    corner drum towers provide elevated defense).

ROLLS, in this order, off the single rng assemble seeds:
  1  s_pref            2 | 3      storey preference (band (2, 3)); ALWAYS 3
                                  at tier 5 — the ring was coming out a
                                  storey short of the multi-ward and the
                                  palace — on the same four-way draw
  2  mirror            p 0.50     east-west plan flip (consumed by assemble)
  3  variant & n_sides:
     3a  v             float      variant draw (none .18, hall_block .20,
                                  square_towers .15, bare_curtain .15,
                                  arc_side .10, keep_drum .10, inward .12)
     3b  n_roll        5 | 6 | 7  side count
  4  depth             7.2 - 7.6 m range depth
  5  jitter            0.10 - 0.26 court vertex angle & radius jitter
  6  hall_pref         0 | 1      prefer primary or secondary candidate opposite gate
  7  lg_choice         float      selection within lodging ranges for long gallery
  8  optional_rooms    draws by catalog/archetype weights
  9  style             tint, moat, tower_shape, quirks

WAIVES:
  - battlements: enclosure curtain ranges have high pitched roofs; corner drum
    towers provide elevated defense.
  - nursery: waived when household has zero cradles (else placed on z1).

VARIANT inward (roll 3a >= 0.88) — the ring with a re-entrant corner:
  - ONE vertex is pushed INTO the yard, so the court is a CONCAVE polygon
    with a tower standing in the dent (the user's sketch, 2026-09-21).
  - The vertex takes NO roll of its own: it is the one furthest from the gate
    that is neither the gate's own (0, 1) nor one the hall or service range
    docks (h_edge, h_edge + 1, h_edge + 2). Six sides minimum — a pentagon
    can leave no vertex free at all.
  - The push is measured from the CHORD between the vertex's neighbours, not
    from the vertex: 0.35-0.5 of the distance to the centroid leaves a
    hexagon's corner still outside that chord (the chord sits at half the
    circumradius) and the ring stays convex with nothing to see. The vertex
    lands 0.25-0.40 of the way from the chord to the centroid, off ``jitter``.
  - ``clip_court(convex=False)`` keeps the vertex order, so the re-entrant
    corner is chamfered on the OUTSIDE of the dent. ``wedge_drum`` needs no
    reflex branch: it keeps the side of each cut line that holds the corner
    cell's own centroid, which is the side away from the court at a reflex
    vertex too. The drum there is about a third the area of a convex one and
    usually too small to split, so it stays a plain stair tower.
  - The court shrinks, so the 40 m nav cap is never the binding constraint.

VARIANT keep_drum (roll 3a in [0.78, 0.88)) — Berkeley's great round tower "A":
  - ONE vertex carries a drum of twice the corner drums' radius, pushed along
    the interior bisector so it BITES into the court: the courtyard polygon is
    the clipped court MINUS the keep, and is therefore CONCAVE. Every other
    vertex keeps its wedge_drum.
  - The vertex takes NO roll of its own (the draw count is law): it is the
    vertex furthest from the gate that is neither the gate's own (0, 1) nor
    one of the hall range's two (h_edge, h_edge + 1) — the screens, buttery,
    pantry and cellar stair all door into those drums — and ``hall_pref``
    picks between the two best that can actually seat a keep.
  - The keep is cut by a line parallel to the court chord into
    keep_lobby_{z} (kind "mural_passage", the neck plus the bite: the two
    galleries door into IT, so the perimeter walk never crosses the lord's
    chamber) and the keep chamber, itself cut back to the inner edge of
    keep_stair_{z}, the keep's own stacked 2.6 m stair cell.
  - Chambers: z0 keep_armoury ("Keep Armoury", the gate range keeps the one
    guard room), z1 keep_chamber ("Keep Chamber", state_chamber), z2
    keep_lord ("The High Chamber", family_chamber) — never a Solar, which
    stays over the hall.
  - Massed as one "cyl" tower a storey above the corner drums.
  - A seed whose vertices cannot seat a keep falls back like any other
    variant, on the same draws, and never re-rolls.
"""
from __future__ import annotations

import math
import os
import random
import zlib
from typing import Any

from shapely import affinity
from shapely.geometry import Point, Polygon, box as sbox

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from . import catalog
from . import geometry as G
from . import polyrooms as _pr
from .strips import (
    role_min,
    role_run,
    ASPECT_EXEMPT,
    ASPECT_MIN,
    GALLERY_DEPTH,
    GRAMMAR_MIN_W,
    LODGING_AREA,
    NARROW_EXEMPT,
    RANGE_DEPTH,
    SMALL_KINDS,
    SMALL_MIN_W,
    state_project,
    state_run,
    TOWER_APOTHEM,
    Strip,
    partition_spans,
    spread,
    weighted,
)

BAND = (2, 3)
COURT_BOUNDS_CAP = 39.5
LONG_GALLERY_DEPTH = 4.0
# How far the great hall may stand PROUD of its range on the outer side to
# reach its tier's area. Past this the hall stops being a hall in a range.
HALL_PROJ_CAP = 12.0
# The trades that stand in the bailey when the ring has no run left for them.
BAILEY_ESSENTIALS = frozenset({"bakehouse", "brewhouse", "laundry", "mews",
                               "dairy", "still_room", "smithy", "kennels"})
# A hall standing INTO the court may not eat it: the yard keeps this much of
# the ground it had before the bay was cut out of it.
HALL_BAY_COURT_KEEP = 0.60


def _strip_quad(st, u0: float, v0: float, u1: float, v1: float) -> list[list[float]]:
    """A strip-frame box as a plan-frame QUADRILATERAL (``Strip.to_rect``
    gives the axis-aligned bounds, which is a different shape on a turned
    range). Wound the same way round as the strip's own frame."""
    ax, ay = st.axis
    bx, by = st.across
    ox, oy = st.origin
    return [[round(ox + ax * u + bx * v, 3), round(oy + ay * u + by * v, 3)]
            for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]

ORDINALS = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh")

DEFAULT_OPTIONAL = {
    "still_room": 0.5,
    "dairy": 0.6,
    "bakehouse": 0.55,
    "brewhouse": 0.55,
    "laundry": 0.5,
    "servants_hall": 0.5,
    "steward_room": 0.6,
    "smithy": 0.5,
    "stables": 0.45,
    "kennels": 0.35,
    "armoury": 0.6,
    "mews": 0.5,
    "study": 0.45,
    "wardrobe": 0.6,
    "counting": 0.6,
}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items() if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w} if w else dict(DEFAULT_OPTIONAL)
    except Exception:
        return dict(DEFAULT_OPTIONAL)


# --- the keep_drum variant: Berkeley's great tower, inverted into the ring ---
KEEP_STAIR_SIDE = 2.6          # the keep's own newel stair cell, identical on every storey
KEEP_LOBBY_DEPTHS = (2.2, 1.8, 1.4)   # the neck the galleries thread through, tried in order
KEEP_ROOM_MIN_W = 3.55         # GRAMMAR_MIN_W and a margin: the keep chamber is a living room
# assemble hangs a door on 0.9 m of shared wall, but it measures AFTER the
# mirror, the centring and the 3 dp rounding: a span of 0.92 here can come out
# 0.89 there and the audit rejects the door. Hang a new one only on 1.1 m, and
# treat anything under 1.05 as a wall that may not survive the trip.
DOOR_SPAN_SAFE = 1.1
DOOR_SPAN_DOUBTFUL = 1.05


def _half_plane(origin, normal, big: float = 400.0):
    """The half-plane ``{p : (p - origin) . normal <= 0}`` as a big box."""
    ang = math.degrees(math.atan2(normal[1], normal[0]))
    return affinity.translate(affinity.rotate(sbox(-big, -big, big, 0.0), ang - 90.0, origin=(0, 0)),
                              xoff=origin[0], yoff=origin[1])


def _ring(shape) -> list[list[float]]:
    """A shapely polygon as a CCW ring of [x, y] with no repeated closing point."""
    coords = list(shape.exterior.coords)[:-1]
    if not shape.exterior.is_ccw:
        coords = coords[::-1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in coords]


def _wall_span(a: dict, b: dict) -> float:
    """The longest straight run two rooms of ANY shape share; 0.0 when none.
    assemble's door pass needs 0.9 m of it before it will hang a door."""
    from shapely.geometry import LineString, MultiLineString
    try:
        inter = G.shape_of(a).boundary.buffer(G.EPS).intersection(G.shape_of(b).boundary)
    except Exception:
        return 0.0
    if inter.is_empty:
        return 0.0
    if isinstance(inter, LineString):
        lines = [inter]
    elif isinstance(inter, MultiLineString):
        lines = list(inter.geoms)
    else:
        lines = [g for g in getattr(inter, "geoms", []) if isinstance(g, LineString)]
    if not lines:
        return 0.0
    return float(max(seg.length for seg in lines))


# ``inscribed_box`` and ``stair_cells`` live in ``polyrooms`` -- ONE copy for
# the whole grammar. These are the enclosure's old names for them.
_inscribed_box = _pr.inscribed_box


def _stair_cells(shape, side: float = KEEP_STAIR_SIDE, step: float = 0.1,
                 across: float | None = None):
    return _pr.stair_cells(shape, side=side, step=step, across=across)


def _law_w(kind: str, w_req: float, room_depth: float) -> float:
    """The width an ESSENTIAL room is laid at in a range ``room_depth`` deep:
    the width it asked for, the width law's floor, and -- unless its kind is
    exempt -- the proportion law's 55 %. A 4.8 m great chamber in an 8.8 m
    range is "too skinny" and throws the whole plan away."""
    floor = SMALL_MIN_W if kind in SMALL_KINDS else GRAMMAR_MIN_W
    if kind not in ASPECT_EXEMPT:
        floor = max(floor, round(ASPECT_MIN * room_depth + 0.05, 2))
    if kind == "council":
        # its board and ten seats (strips.role_min) across THIS range's
        # depth, not the ring's it was queued against: a 7 m council in a
        # 7 m range seated 8
        floor = max(floor, role_run("council", room_depth))
    return max(w_req, floor)


def _cell_widths(room_depth: float, min_floor: float = 4.2,
                 pref_floor: float = 5.0) -> tuple[float, float]:
    """The minimum and preferred WIDTH of a cell cut across a range
    ``room_depth`` metres deep.

    THE PROPORTION LAW wants a room's short side at 55 % of its long one, and
    a range is no longer the flat 7.2-7.6 m it used to be: a 4.2 m cell in an
    8.8 m range is "too skinny" and fails validate_plan. The floors stay what
    they were for a shallow range, so a 7 m ring lays exactly the cells it
    always did."""
    return (max(min_floor, round(0.57 * room_depth, 2)),
            max(pref_floor, round(0.64 * room_depth, 2)))


DRUM_STAIR_DEPTH = 2.6         # the stair cell's depth off the drum's court chord


def _largest(g):
    """The biggest part of a possibly-multi geometry (a cut can shear off a
    sliver at a reflex corner)."""
    if g.is_empty:
        return g
    if g.geom_type == "MultiPolygon":
        return max(g.geoms, key=lambda q: q.area)
    return g


STRAIGHT_FLIGHT = (4.0, 5.0)   # the great stair: 4 m across the tower, 5 m of run


def _drum_parts(poly, vertex, prev_v, next_v, cell: float, flight: bool = False):
    """Split a corner drum into a CHAMBER and its stair cell.

    A drum is a big room — about 1.5 range depths across, 80-100 m^2 — and
    stacking a stair through the whole of it wasted the best space in the
    castle (the user, 2026-09-21: "the towers are huge in comparison to the
    rooms"). Cut it the way ``_keep_parts`` cuts the great tower: ONE line
    parallel to the COURT CHORD (the flat face the drum shares with the yard,
    between the two range-end docks), ``DRUM_STAIR_DEPTH`` out. The court-side
    slab is the stair cell — it keeps the drum's own key, so every door and
    every stair already hung on ``drum{i}_{z}`` still lands on it — and the
    outer bulge is the chamber.

    The cell takes the WHOLE chord face, not a 2.6 m square centred on it: a
    square reaches neither dock, and the galleries (which end on the
    range-end lines, in the 2.2 m nearest the court) then have no wall left
    to door through. Measured over 242 drums: 0 kept both gallery doors with
    the square, 242 of 242 with the slab.

    The cut is measured from the drum's own COURT-SIDE EXTREME, not from the
    chord. For a wedge_drum they are the same line — the chord's two ends are
    the drum's nearest points to the yard — so this changes nothing there.
    For a drum that BITES the court (keep_drum, section 4's bite) the extreme
    is the tip of the bite, and the cell becomes the stair turret standing in
    the yard while the chamber keeps the whole body and both dock faces.

    Never subtract the cell as a hole — the ring would keep only the exterior
    and the two would share nothing. Returns None when the chamber is too
    small for the width law, and the caller keeps the plain stair tower."""
    P = Polygon(poly)
    if not P.is_valid or P.area < 12.0:
        return None

    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(b):
        dx, dy = float(b[0]) - vx, float(b[1]) - vy
        n_ = math.hypot(dx, dy) or 1.0
        return dx / n_, dy / n_
    up, un = unit(prev_v), unit(next_v)
    ia = (vx + un[0] * cell, vy + un[1] * cell)
    ib = (vx + up[0] * cell, vy + up[1] * cell)
    cl = math.hypot(ib[0] - ia[0], ib[1] - ia[1])
    if cl < 1.0:
        return None
    tx, ty = (ib[0] - ia[0]) / cl, (ib[1] - ia[1]) / cl
    nx, ny = ty, -tx
    c = P.representative_point()
    if (float(c.x) - ia[0]) * nx + (float(c.y) - ia[1]) * ny < 0.0:
        nx, ny = -nx, -ny          # the normal that runs from the chord INTO the drum
    t_min = min((float(px) - ia[0]) * nx + (float(py) - ia[1]) * ny for px, py in poly)
    t_min = min(t_min, 0.0)        # a wedge drum sits on the chord: t_min is 0
    dbg = os.environ.get("ENC_DEBUG")

    def _cut_at(depth_cell: float):
        """The drum cut into a court-side slab of ``depth_cell`` and the
        chamber beyond it. Returns (stair, room, stair_rect, room_rect) or
        None when the chamber will not clear the width law."""
        org_ = (ia[0] + nx * (t_min + depth_cell), ia[1] + ny * (t_min + depth_cell))
        st_ = _largest(P.intersection(_half_plane(org_, (nx, ny))))
        rm_ = _largest(P.intersection(_half_plane(org_, (-nx, -ny))))
        if (st_.geom_type != "Polygon" or rm_.geom_type != "Polygon"
                or st_.is_empty or rm_.is_empty):
            return None
        rr_ = _inscribed_box(rm_)
        if rr_ is None or min(rr_[2] - rr_[0], rr_[3] - rr_[1]) < GRAMMAR_MIN_W:
            return None
        sr_ = _inscribed_box(st_)
        if sr_ is None:
            return None
        return st_, rm_, sr_, rr_

    # NOT EVERY STAIR IS A NEWEL. The tower beside the hall's screens takes a
    # real straight flight where the drum can spare it: the same court-side
    # slab, cut 4 m deep instead of 2.6 so the cell is 4 by 5 rather than a
    # turret. emit reads a stair whose SHORT side clears 3.4 m as "straight",
    # and the enclosure had 412 spiral stairs in a sweep and not one flight.
    # The slab, not an axis-aligned box: the chord is not axis-aligned, and a
    # box cut off it loses the dock faces the screens, the buttery and the
    # galleries all hang their doors on.
    cut = None
    is_flight = False
    if flight:
        # the slab IS the flight: 4 m deep by the chord's own length. Its
        # axis-aligned furnishing box is smaller than that whenever the chord
        # runs diagonally, so the test is the geometry, not the box.
        cand = _cut_at(STRAIGHT_FLIGHT[0])
        if cand is not None and cl >= STRAIGHT_FLIGHT[1]:
            cut = cand
            is_flight = True
        elif dbg:
            print(f"[enc] drum at {vertex}: no room for a straight flight")
    if cut is None:
        cut = _cut_at(DRUM_STAIR_DEPTH)
    if cut is None:
        if dbg:
            print(f"[enc] drum at {vertex}: chamber too narrow to split")
        return None
    stair, room, stair_rect, room_rect = cut
    # A STAIR CELL THAT REACHES NEITHER RANGE IS NOT A STAIR CELL. The cell
    # keeps the drum's key, so the galleries', the courtyard's and the cellar
    # stair's doors all stay hung on it; if the slab has been cut back off
    # both range-end faces those doors have no wall and the audit throws the
    # whole plan away (seed 0 at tier 3, once ranges grew deeper than the
    # 2.6 m slab). A drum that BITES the court is exempt: there the tip IS
    # the cell by design and the chamber holds both docks, and section 8B
    # re-hangs the doors on it.
    if t_min > -0.05:
        from shapely.geometry import LineString
        reach = max(4.0, max(P.bounds[2] - P.bounds[0], P.bounds[3] - P.bounds[1]))
        on = (un[1], -un[0])
        op = (-up[1], up[0])
        contact = []
        for base, nrm in ((ia, on), (ib, op)):
            wall = LineString([base, (base[0] + nrm[0] * reach, base[1] + nrm[1] * reach)])
            try:
                contact.append(float(wall.intersection(stair.buffer(G.EPS)).length))
            except Exception:
                contact.append(0.0)
        if min(contact) < 0.9:
            if dbg:
                print(f"[enc] drum at {vertex}: stair cell reaches the ranges "
                      f"{[round(c_, 2) for c_ in contact]}; keeping a plain stair tower")
            return None
    return {
        "stair_poly": _ring(stair),
        "stair_rect": stair_rect,
        "room_poly": _ring(room),
        "room_rect": room_rect,
        "flight": is_flight,
    }


def _keep_parts(vertex, prev_v, next_v, depth: float, cell: float,
                scale: float = 1.7, room_min_w: float = KEEP_ROOM_MIN_W):
    """The great tower at one court vertex, cut into the rooms it holds.

    ``geometry.keep_drum`` gives a circle 1.7x a corner drum's radius standing
    ON the corner, a fifth of it inside the ring, cut flat only where the two
    flanking ranges dock. It is split by the CHORD between the two dock points
    (the old court line):
    * the court side, the round BITE, is the keep chamber: a big convex
      circular segment facing the yard (Berkeley's round room);
    * the outer side is the KEEP LOBBY, which carries the galleries round
      (they end on the dock faces) and holds the keep's own stair cell at its
      far end, so the perimeter walk never runs through the lord's chamber.
    Returns None when the stair cell cannot sit in the lobby without cutting
    it off a dock face, or the chamber is too narrow for the width law."""
    poly_keep, stations = G.keep_drum(vertex, prev_v, next_v, depth=depth, cell=cell, scale=scale)
    P = Polygon(poly_keep)
    if not P.is_valid or P.area < 8.0:
        return None
    vx, vy = float(vertex[0]), float(vertex[1])

    def unit(b):
        dx, dy = float(b[0]) - vx, float(b[1]) - vy
        n_ = math.hypot(dx, dy) or 1.0
        return dx / n_, dy / n_
    up, un = unit(prev_v), unit(next_v)
    bis = (up[0] + un[0], up[1] + un[1])
    bn = math.hypot(bis[0], bis[1]) or 1.0
    bi = (bis[0] / bn, bis[1] / bn)      # the interior bisector: INTO the court
    ia = (vx + un[0] * stations[1], vy + un[1] * stations[1])
    ib = (vx + up[0] * stations[0], vy + up[1] * stations[0])
    m = ((ia[0] + ib[0]) / 2.0, (ia[1] + ib[1]) / 2.0)

    from shapely.geometry import LineString
    on = (un[1], -un[0])
    op = (-up[1], up[0])
    flanks = [LineString([ia, (ia[0] + on[0] * depth, ia[1] + on[1] * depth)]),
              LineString([ib, (ib[0] + op[0] * depth, ib[1] + op[1] * depth)])]

    def flank_contact(shape) -> tuple[float, float]:
        out = []
        for wall in flanks:
            try:
                out.append(float(wall.intersection(shape.buffer(G.EPS)).length))
            except Exception:
                out.append(0.0)
        return out[0], out[1]

    def _largest(g):
        if g.is_empty:
            return g
        if g.geom_type == "MultiPolygon":
            return max(g.geoms, key=lambda q: q.area)   # a sliver at the dock's reflex corner
        return g
    chamber = _largest(P.intersection(_half_plane(m, (-bi[0], -bi[1]))))
    body = _largest(P.intersection(_half_plane(m, bi)))
    dbg = os.environ.get("ENC_DEBUG")
    if chamber.geom_type != "Polygon" or body.geom_type != "Polygon" or chamber.is_empty or body.is_empty:
        if dbg:
            print(f"[enc] keep at {vertex}: split not two polygons ({chamber.geom_type}, {body.geom_type})")
        return None
    room_rect = _inscribed_box(chamber)
    if room_rect is None or min(room_rect[2] - room_rect[0], room_rect[3] - room_rect[1]) < room_min_w:
        if dbg:
            print(f"[enc] keep at {vertex}: chamber rect {room_rect} too narrow (area {chamber.area:.0f})")
        return None

    options = []
    for rect, axis, sign, cut in _stair_cells(body):
        # cut the lobby back to the stair cell's inner edge: the cell and the
        # sliver of arc beyond it leave the lobby, so the two share a straight
        # 2.6 m wall (subtracting the cell as a hole shared nothing: the ring
        # keeps only the exterior)
        nrm = (((1.0, 0.0) if sign > 0 else (-1.0, 0.0)) if axis == 0
               else ((0.0, 1.0) if sign > 0 else (0.0, -1.0)))
        org = (cut, 0.0) if axis == 0 else (0.0, cut)
        lobby = _largest(body.intersection(_half_plane(org, nrm)))
        if lobby.geom_type != "Polygon" or lobby.is_empty:
            continue
        c_next, c_prev = flank_contact(lobby)
        if min(c_next, c_prev) < 0.9:
            continue   # the stair cell has cut the lobby off a dock face
        lobby_rect = _inscribed_box(lobby)
        if lobby_rect is None:
            continue
        cxr, cyr = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
        far = -((cxr - m[0]) * bi[0] + (cyr - m[1]) * bi[1])   # outward distance from the chord
        options.append((round(far, 3), rect, lobby, lobby_rect))
    if not options:
        if dbg:
            print(f"[enc] keep at {vertex}: no stair cell leaves the lobby on both dock faces "
                  f"(body area {body.area:.0f}, cells tried {len(list(_stair_cells(body)))})")
        return None
    options.sort(key=lambda o: o[0], reverse=True)   # the stair at the far end of the lobby
    _far, stair_rect, lobby, lobby_rect = options[0]
    xs = [q[0] for q in poly_keep]
    ys = [q[1] for q in poly_keep]
    split = {
        "lobby_poly": _ring(lobby),
        "lobby_rect": lobby_rect,
        "room_poly": _ring(chamber),
        "room_rect": room_rect,
        "stair_rect": stair_rect,
    }
    out = dict(split)
    out.update({
        "keep": poly_keep,
        "stations": (float(stations[0]), float(stations[1])),
        "bbox": [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)],
        "splits": [split],
    })
    return out


def _keep_vertices(c_work: list, nc: int, h_edge: int) -> list[int]:
    """The vertices a keep may stand on, best first. Never the gate's two
    (0 and 1) and never the two the hall range's drums stand on (h_edge and
    h_edge + 1): the screens, the buttery, the pantry and the cellar stair all
    door into those drums. Ranked by distance from the gate's midpoint — the
    great tower stands away from the gate. No roll of its own: the draw count
    is law, so ``hall_pref`` picks between the two best."""
    gx = (c_work[0][0] + c_work[1 % nc][0]) / 2.0
    gy = (c_work[0][1] + c_work[1 % nc][1]) / 2.0
    banned = {0, 1 % nc, h_edge % nc, (h_edge + 1) % nc}
    cands = [i for i in range(nc) if i not in banned]
    cands.sort(key=lambda i: (-math.hypot(c_work[i][0] - gx, c_work[i][1] - gy), i))
    return cands


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Solve an enclosure castle layout for fort_id and manifest."""
    from db.castle_plan import (
        BED_ASSET_CAPACITY,
        GROUNDS_SIZE_BY_TIER,
        GUEST_THEMES,
        PLAN_VERSION,
        _Draft,
        _chamber_name,
        _first_name,
        _room_role,
        _shared_lodging_name,
    )

    tier = int(manifest["tier"])
    dem = _budget.demand_of(manifest)
    lord_req = dem.lord
    chambers_req = list(dem.chambers)
    dorms_req = list(dem.dorms)
    garrison_req = dem.garrison

    themes = list(GUEST_THEMES)
    rng.shuffle(themes)

    # --- 1. Rolls in strict order --------------------------------------------
    if tier <= 3:
        s_pref = rng.choice((2, 2, 3))
    elif tier == 4:
        s_pref = rng.choice((2, 3, 3))
    else:
        # THE TIER-5 RING WAS A STOREY SHORT and three floors were forced on
        # it to make the room count up. The state rooms are sized by tier
        # now (strips.STATE_ROOM_AREA: a 320 m^2 hall at tier 5 against 150
        # at tier 1), so the parity comes from GRANDEUR rather than from a
        # storey nobody asked for, and one ring in four is two floors again.
        # Same draw — choice over four still calls _randbelow(4).
        s_pref = rng.choice((2, 3, 3, 3))
    if tier <= 2:
        s_pref = 2      # (PLAN_CT2 P1) the draw is made; a Count's household still stays on two storeys

    mirror = rng.random() < 0.5

    # Roll 3: variant and side count (always both drawn in strict order)
    v = rng.random()                        # roll 3a: the variant
    n_roll = rng.choice((5, 6, 7))          # roll 3b: the side count (always drawn)
    variant = ("none" if v < 0.18 else "hall_block" if v < 0.38 else "square_towers" if v < 0.53
               else "bare_curtain" if v < 0.68 else "arc_side" if v < 0.78
               else "keep_drum" if v < 0.88 else "inward")
    variant_rolled = variant   # what the dice said; plan["variant"] is what was built
    # Seven sides fit under the 40 m court cap only with ~17 m edges, which
    # starves the service range (cannot_build) on most tier-3 rosters: seven
    # is for the big castles. Same draw count.
    if tier <= 3 and n_roll == 7:
        n_roll = 6
    if variant in ("none", "hall_block", "square_towers", "keep_drum"):
        n_sides = n_roll
    elif variant in ("bare_curtain", "inward"):
        # inward: the re-entrant vertex may be neither the gate's nor one of
        # the three the hall and service ranges dock; a pentagon can leave no
        # vertex free at all. Six is the floor. Same draw count.
        n_sides = max(6, n_roll)
    elif variant == "arc_side":
        n_sides = 6   # a hexagon; the arc splits one edge into three facets -> 8 vertices
    else:
        n_sides = n_roll

    orig_s_pref = s_pref
    if variant == "bare_curtain":
        # Lodgings displaced from bare edges move to a forced third storey (z2)
        s_pref = 3

    # WEIGHTED DEPTH. The roll is the same uniform draw it always was; what it
    # buys is now a spread with a peak (strips.RANGE_DEPTH): most rings about
    # 7.4 m deep, a few at 6.4 and a few at 9.0, where 7.2-7.6 gave every
    # enclosure in the realm the same section.
    depth_roll = rng.uniform(7.2, 7.6)
    depth_t = (depth_roll - 7.2) / 0.4
    depth = round(spread(depth_roll, 7.2, 7.6, RANGE_DEPTH), 2)
    depth_hall = round(12.0 + 2.0 * depth_t, 2)

    # WEIGHTED APOTHEM. The corner cell was depth * 0.4 exactly, so the drums
    # were a function of the ranges and never surprised anyone. It is now its
    # own weighted size (strips.TOWER_APOTHEM: 2.6-4.4, peak 3.2) off a crc32
    # of the seed -- no draw, so no roll below moves -- and the per-vertex
    # cells keep their old proportionality to the two depths that meet there.
    apothem = round(weighted((zlib.crc32(f"{seed}:apothem".encode()) % 1000) / 999.0,
                             TOWER_APOTHEM), 2)
    cell = round(apothem, 3)   # ranges start here past each vertex (geometry.wedge_drum)
    # THE GREAT TOWER. One corner in ten carries a drum of 5-6 m apothem
    # instead of its 3 m one, so a ring can have one tower that dominates it.
    # crc32 again, and _build_layout drops it if it starves a range.
    great_tower = zlib.crc32(f"{seed}:great_tower".encode()) % 100 < 10
    great_apothem = round(5.0 + (zlib.crc32(f"{seed}:great_size".encode()) % 11) / 10.0, 2)
    # THE GATEHOUSE, three crc32 gates and no roll: the passage slides off
    # centre (p 0.5, up to a third of the edge either way), two rings in five
    # carry a twin-towered gatehouse rather than a hole in a flat wall, and
    # the porter's side and the guard's side may change places.
    gate_shift = zlib.crc32(f"{seed}:gate_shift".encode()) % 100 < 50
    gate_slide = ((zlib.crc32(f"{seed}:gate_slide".encode()) % 201) - 100) / 300.0
    twin_gate = zlib.crc32(f"{seed}:gatehouse".encode()) % 100 < 40
    gate_flip = zlib.crc32(f"{seed}:gate_order".encode()) % 2 == 1
    jitter = round(rng.uniform(0.10, 0.26), 3)   # the references are IRREGULAR polygons, not regular ones

    hall_pref = 0 if rng.random() < 0.6 else 1
    lg_choice = rng.random()

    weights = _optional_weights(tier)
    opt = {k: rng.random() < p for k, p in weights.items()}

    # MIXED TOWERS. A real ring seldom repeats one tower eight times: Bodiam's
    # are round at the corners and square in the middles. tower_mix rides the
    # EXISTING tower_shape choice plus a crc32 of the seed, so it costs no
    # draw and moves no later roll. "mixed" gives every vertex its own shape.
    tower_mix = ("square" if variant == "square_towers"
                 else "mixed" if zlib.crc32(f"{seed}:tower_mix".encode()) % 100 < 30
                 else "round")

    style = {
        "tint": [round(rng.uniform(0.85, 1.05), 3) for _ in range(3)],
        "moat": False,
        "tower_shape": "square" if variant == "square_towers" else "round",
        "tower_mix": tower_mix,
        "quirks": [],
        "faith": faith_id,
    }

    # --- 2. Sizing & Geometry ------------------------------------------------
    # The gate range needs ~19.5 m of edge (gate passage, porter's lodge,
    # guard room and gaol at their minimum widths plus a corner cell each
    # end); a 7-gon at radius 23 has 20 m edges and the jitter takes the
    # rest (seeds 17/18 at tier 3 failed attempt 0 with 2.5 m gate rooms).
    # More sides, bigger ring: every edge keeps ~26 m whatever n is.
    radius = {5: 23.0, 6: 25.0, 7: 27.0, 8: 30.0}.get(n_sides, 23.0)
    if variant == "square_towers":
        square_side = 1.5 * depth
        extra = (square_side / 2.0) * math.sqrt(2) - cell
        radius += extra
    court = G.court_polygon(rng, n_sides, radius, jitter=jitter, flat_south=True)

    def _gate_on_longest(c):
        """Turn the (CCW) court so its LONGEST edge is the flat south edge and
        make it edge 0. court_polygon flattens the LOWEST edge, which after the
        jitter is often a short one, and the gate range (gate passage, porter,
        guard room, gaol) needs ~13 m of run: rotating the ring costs nothing
        and keeps every variant its seed rolled, where a fallback would not."""
        nc = len(c)
        k = max(range(nc), key=lambda i: math.hypot(c[(i + 1) % nc][0] - c[i][0],
                                                   c[(i + 1) % nc][1] - c[i][1]))
        dx, dy = c[(k + 1) % nc][0] - c[k][0], c[(k + 1) % nc][1] - c[k][1]
        th = -math.atan2(dy, dx)          # edge k -> +x; CCW puts the ring above it
        ct, st_ = math.cos(th), math.sin(th)
        cx = sum(p[0] for p in c) / nc
        cy = sum(p[1] for p in c) / nc
        out = []
        for px, py in c:
            x, y = px - cx, py - cy
            out.append([round(cx + x * ct - y * st_, 3), round(cy + x * st_ + y * ct, 3)])
        return out[k:] + out[:k]

    court = _gate_on_longest(court)
    n = len(court)

    arc_edges: set[int] = set()      # facet edge indices (arc_side only)
    arc_turns: set[int] = set()      # drumless vertex indices (arc_side only)
    if variant == "arc_side":
        # Colditz: one side of the ring CURVES as three short straight ranges
        # turning gently (~20 deg) at two drumless corners. The arc replaces the
        # LONGEST edge that is not the gate (0), the hall or the service edge:
        # with a hexagon and the hall pinned to edge 4 (service 5), that is the
        # longest of edges 1, 2 and 3. Two vertices are inserted on that edge's
        # chord at 1/3 and 2/3, pushed OUTWARD (the ring stays convex), so the
        # court keeps its size under the nav cap and every other range keeps
        # its run. (A first version bent the hall and service edges themselves
        # and every arc seed fell back in cannot_build.)
        def _elen(c, i):
            return math.hypot(c[(i + 1) % len(c)][0] - c[i][0], c[(i + 1) % len(c)][1] - c[i][1])
        # the arc spans TWO adjacent free edges (1+2 or 2+3): a ~40 m chord
        # gives three facets of ~13 m, enough run for a room each; a single
        # edge gave 7 m facets that failed the range guard every time
        a = max((1, 2), key=lambda i: _elen(court, i) + _elen(court, i + 1))
        p0, p3 = court[a], court[(a + 2) % n]
        cdx, cdy = p3[0] - p0[0], p3[1] - p0[1]
        cL = math.hypot(cdx, cdy) or 1.0
        cx0 = sum(q[0] for q in court) / n
        cy0 = sum(q[1] for q in court) / n
        nx, ny = -cdy / cL, cdx / cL
        mid = ((p0[0] + p3[0]) / 2.0, (p0[1] + p3[1]) / 2.0)
        if (mid[0] + nx - cx0) ** 2 + (mid[1] + ny - cy0) ** 2 < (mid[0] - cx0) ** 2 + (mid[1] - cy0) ** 2:
            nx, ny = -nx, -ny          # outward
        h_arc = 0.18 * cL / 3.0        # ~20 deg turns at the two new corners
        q1 = [round(p0[0] + cdx / 3.0 + h_arc * nx, 3), round(p0[1] + cdy / 3.0 + h_arc * ny, 3)]
        q2 = [round(p0[0] + 2 * cdx / 3.0 + h_arc * nx, 3), round(p0[1] + 2 * cdy / 3.0 + h_arc * ny, 3)]
        court = court[:a + 1] + [q1, q2] + court[a + 2:]   # drops the old vertex a+1
        n = len(court)
        arc_edges = {a, a + 1, a + 2}
        arc_turns = {a + 1, a + 2}

    def _min_edge(c):
        # the arc's facets are short by design (a third of an edge each)
        nc = len(c)
        return min(math.hypot(c[(i + 1) % nc][0] - c[i][0], c[(i + 1) % nc][1] - c[i][1])
                   for i in range(nc) if i not in arc_edges)

    def _is_convex(c):
        p = Polygon(c)
        return p.is_valid and p.equals(p.convex_hull)

    def _fallback_none():
        # If an edge is shorter than 10 m or the variant cannot be built for this seed,
        # set variant = "none" and n_sides = 5 and rebuild the court from a local rng
        # so the main rng's draw count is unchanged (commit def8866 guarantee).
        nonlocal variant, n_sides, court, n, s_pref, tower_mix
        variant = "none"
        n_sides = 5
        s_pref = orig_s_pref
        if tower_mix == "square":
            tower_mix = "round"      # square_towers is what was abandoned
        style["tower_shape"] = "round"
        style["tower_mix"] = tower_mix
        local_rng = random.Random(seed ^ 0x5A5A)
        court = _gate_on_longest(G.court_polygon(local_rng, n_sides, radius, jitter=jitter, flat_south=True))
        n = len(court)

    if not _is_convex(court) or _min_edge(court) < 10.0:
        if os.environ.get("ENC_DEBUG"):
            print(f"[enc] {fort_id}: fallback at court check: convex={_is_convex(court)} min_edge={_min_edge(court):.1f} variant={variant}")
        _fallback_none()

    def _turn_shape(vertex, prev_vertex, next_vertex, depth, cell=None,
                    depth_prev=None, depth_next=None):
        dp = float(depth_prev) if depth_prev is not None else float(depth)
        dn = float(depth_next) if depth_next is not None else float(depth)
        c_i = float(cell) if cell is not None else max(dp, dn) * 0.4
        vx, vy = float(vertex[0]), float(vertex[1])

        def unit(bx, by):
            dx, dy = bx - vx, by - vy
            n_ = math.hypot(dx, dy) or 1.0
            return dx / n_, dy / n_
        up = unit(float(prev_vertex[0]), float(prev_vertex[1]))
        un = unit(float(next_vertex[0]), float(next_vertex[1]))
        on = (un[1], -un[0])
        op = (-up[1], up[0])
        ia = (vx + un[0] * c_i, vy + un[1] * c_i)
        ib = (vx + up[0] * c_i, vy + up[1] * c_i)
        oa = (ia[0] + on[0] * dn, ia[1] + on[1] * dn)
        ob = (ib[0] + op[0] * dp, ib[1] + op[1] * dp)
        det = un[0] * (-up[1]) - un[1] * (-up[0])
        if abs(det) < 1e-9:
            O = ((oa[0] + ob[0]) / 2.0, (oa[1] + ob[1]) / 2.0)
        else:
            rx, ry = ob[0] - oa[0], ob[1] - oa[1]
            t = (rx * (-up[1]) - ry * (-up[0])) / det
            O = (oa[0] + un[0] * t, oa[1] + un[1] * t)

        poly_pts = [ib, ob, O, oa, ia]
        poly_geom = Polygon(poly_pts)
        if not poly_geom.exterior.is_ccw:
            poly_pts = poly_pts[::-1]
            poly_geom = Polygon(poly_pts)
        poly = [[round(x, 3), round(y, 3)] for x, y in poly_pts]

        c = poly_geom.centroid
        cx, cy = float(c.x), float(c.y)
        best = [round(cx - 1.0, 3), round(cy - 1.0, 3), round(cx + 1.0, 3), round(cy + 1.0, 3)]
        for half in [x * 0.25 for x in range(4, 40)]:
            cand = sbox(cx - half, cy - half, cx + half, cy + half)
            if poly_geom.buffer(0.02).contains(cand):
                best = [round(cx - half, 3), round(cy - half, 3), round(cx + half, 3), round(cy + half, 3)]
            else:
                break
        xs = [q[0] for q in poly]
        ys = [q[1] for q in poly]
        bb = [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]
        return poly, best, bb

    # THE COUNCIL ON THE GATE RANGE (see section 8, Edge 0): whether this
    # build moved an evicted council there, and whether doing so cost the
    # roster a room (an owner spilled, an essential unseated). The caller
    # rebuilds the old way when it did. _build_layout draws no roll, so the
    # rebuild is the old plan exactly.
    council_gate_state = {"moved": False, "trouble": False, "to_bailey": 0}

    def _build_layout(v_curr: str, n_curr: int, sp_curr: int, court_curr: list,
                      council_gate: bool = True) -> dict | None:
        council_gate_state["moved"] = False
        council_gate_state["trouble"] = False
        council_gate_state["to_bailey"] = 0
        c_work = [list(pt) for pt in court_curr]
        nc = len(c_work)

        if v_curr == "arc_side":
            # the hall opposite the gate on the far side of the arc: the two
            # edges nearest nc/2 that are not facets, hall_pref picking as ever
            # never the LAST edge: the service range is h_edge + 1, and
            # h_edge = nc - 1 lays it straight on top of the gate range (the
            # other branch's ranking never reaches nc - 1, so only the arc
            # could do it; tier 5 seed 7 built nine overlapping rooms)
            free = [i for i in range(1, nc - 1)
                    if i not in arc_edges and (i + 1) % nc not in arc_edges]
            cands = sorted(free, key=lambda i: (abs(i - nc / 2.0), i))[:2]
            h_edge = cands[0] if hall_pref == 0 else cands[-1]
        else:
            cands = sorted(range(1, nc), key=lambda i: (abs(i - nc / 2.0), i))[:2]
            cands.sort(key=lambda idx: math.hypot(c_work[(idx + 1) % nc][0] - c_work[idx][0],
                                                 c_work[(idx + 1) % nc][1] - c_work[idx][1]),
                       reverse=True)
            h_edge = cands[0] if hall_pref == 0 else cands[1]

        drumless = set(arc_turns) if v_curr == "arc_side" else set()

        # --- variant inward: ONE vertex pushed into the yard ----------------
        # The user's sketch: a ring with a re-entrant corner and a tower
        # standing in it, so the court is a CONCAVE polygon. The vertex is the
        # one furthest from the gate that is neither the gate's own (0, 1) nor
        # one the hall or service range docks (h_edge, h_edge + 1, h_edge + 2)
        # — the screens, buttery, pantry and cellar stair all door into those.
        # It takes NO roll of its own (the draw count is law): the push comes
        # off ``jitter``.
        #
        # The push is measured from the CHORD between the vertex's neighbours,
        # not from the vertex: 0.35-0.5 of the distance to the centroid leaves
        # a hexagon's corner still OUTSIDE that chord (a hexagon's chord sits
        # at half the circumradius), so the ring stayed convex and there was
        # no dent to see. From the chord inward, every seed is re-entrant.
        inward_K: int | None = None
        if v_curr == "inward":
            gx = (c_work[0][0] + c_work[1 % nc][0]) / 2.0
            gy = (c_work[0][1] + c_work[1 % nc][1]) / 2.0
            banned = {0, 1 % nc, h_edge % nc, (h_edge + 1) % nc, (h_edge + 2) % nc}
            cands_k = sorted((i for i in range(nc) if i not in banned),
                             key=lambda i: (-math.hypot(c_work[i][0] - gx, c_work[i][1] - gy), i))
            if not cands_k:
                return None
            inward_K = cands_k[0]
            pv_k, nv_k = c_work[(inward_K - 1) % nc], c_work[(inward_K + 1) % nc]
            cx_r = sum(q[0] for q in c_work) / nc
            cy_r = sum(q[1] for q in c_work) / nc
            ax_k, ay_k = nv_k[0] - pv_k[0], nv_k[1] - pv_k[1]
            L2_k = ax_k * ax_k + ay_k * ay_k or 1.0
            t_k = ((c_work[inward_K][0] - pv_k[0]) * ax_k
                   + (c_work[inward_K][1] - pv_k[1]) * ay_k) / L2_k
            fx_k, fy_k = pv_k[0] + ax_k * t_k, pv_k[1] + ay_k * t_k    # foot on the chord
            g_k = 0.25 + 0.15 * min(1.0, max(0.0, (jitter - 0.10) / 0.16))
            c_work[inward_K] = [round(fx_k + (cx_r - fx_k) * g_k, 3),
                                round(fy_k + (cy_r - fy_k) * g_k, 3)]

        dh_act = depth_hall if v_curr == "hall_block" else depth
        d_edge = [dh_act if i == h_edge else depth for i in range(nc)]
        # the apothem is the drum's own size now, not depth * 0.4; an edge
        # deeper than the ring (the hall_block range) still pushes its corner
        # out by the same 0.4 of the extra depth it always did
        c_cells = [round(apothem + 0.4 * (max(d_edge[(i - 1) % nc], d_edge[i]) - depth), 3)
                   for i in range(nc)]
        for i in drumless:
            # a mitred turn, not a drum: the corner cell is the mitre wedge
            c_cells[i] = 1.5

        def cannot_build(c_poly, cells_list, h_e) -> bool:
            for i in range(len(c_poly)):
                el = math.hypot(c_poly[(i + 1) % len(c_poly)][0] - c_poly[i][0],
                                c_poly[(i + 1) % len(c_poly)][1] - c_poly[i][1])
                avail = el - cells_list[i] - cells_list[(i + 1) % len(c_poly)]
                if i == 0:
                    # the gate range: gate passage 3.2 + porter 3.4 + guard 3.2
                    # + a 3.2 gaol; short of this the porter, guard and gaol
                    # come out 1.4-2.5 m wide and fail the width law (seeds
                    # 17/18 at tier 3 retried for exactly this)
                    if avail < 13.0:
                        return True
                elif i == h_e:
                    if avail < 8.2:
                        return True
                elif i == (h_e + 1) % len(c_poly):
                    if avail < 9.4:
                        return True
                else:
                    if avail < 3.4:
                        return True
            return False

        # THE GREAT TOWER: one ring in ten has a corner drum of 5-6 m apothem
        # among its 3 m ones, so the silhouette has a dominant tower. Never
        # the gate's two vertices and never the hall range's (the screens, the
        # buttery, the pantry and the cellar stair all door into those), and
        # dropped outright on a seed where it would starve a range of its
        # last rooms -- the cell is what a range gives up at each end.
        if great_tower:
            for k_g in _keep_vertices(c_work, nc, h_edge):
                if k_g in drumless:
                    continue
                trial = list(c_cells)
                trial[k_g] = round(max(trial[k_g], great_apothem), 3)
                if not cannot_build(c_work, trial, h_edge):
                    c_cells = trial
                    break

        if cannot_build(c_work, c_cells, h_edge):
            if os.environ.get("ENC_DEBUG"):
                print(f"[enc] {fort_id}: cannot_build ({v_curr}, n={nc}, h_edge={h_edge}) edges="
                      + str([round(math.hypot(c_work[(i + 1) % nc][0] - c_work[i][0], c_work[(i + 1) % nc][1] - c_work[i][1]), 1) for i in range(nc)]))
            if v_curr == "bare_curtain":
                return None
            local_rng = random.Random(seed ^ 0x5A5A)
            c_work = G.court_polygon(local_rng, 5, radius, jitter=jitter, flat_south=True)
            nc = len(c_work)
            bi = min(range(nc), key=lambda i: (c_work[i][1] + c_work[(i + 1) % nc][1]) / 2.0)
            c_work = c_work[bi:] + c_work[:bi]
            cands = sorted(range(1, nc), key=lambda i: (abs(i - nc / 2.0), i))[:2]
            cands.sort(key=lambda idx: math.hypot(c_work[(idx + 1) % nc][0] - c_work[idx][0],
                                                 c_work[(idx + 1) % nc][1] - c_work[idx][1]),
                       reverse=True)
            h_edge = cands[0] if hall_pref == 0 else cands[1]
            dh_act = depth
            d_edge = [depth] * nc
            c_cells = [apothem] * nc
            v_curr = "none"
            drumless = set()      # a fallback ring has a drum on every corner
            inward_K = None       # ...and no re-entrant corner

        clipped_poly = G.clip_court(c_work, cell, cells=c_cells, convex=inward_K is None)
        bx1, by1, bx2, by2 = Polygon(clipped_poly).bounds
        span = max(bx2 - bx1, by2 - by1)
        if span > COURT_BOUNDS_CAP:
            sc = COURT_BOUNDS_CAP / span
            c_work = [[round(x * sc, 3), round(y * sc, 3)] for x, y in c_work]
            clipped_poly = G.clip_court(c_work, cell, cells=c_cells, convex=inward_K is None)

        if cannot_build(c_work, c_cells, h_edge):
            if os.environ.get("ENC_DEBUG"):
                print(f"[enc] {fort_id}: cannot_build ({v_curr}, n={nc}, h_edge={h_edge}) edges="
                      + str([round(math.hypot(c_work[(i + 1) % nc][0] - c_work[i][0], c_work[(i + 1) % nc][1] - c_work[i][1]), 1) for i in range(nc)]))
            if v_curr == "bare_curtain":
                return None
            local_rng = random.Random(seed ^ 0x5A5A)
            c_work = G.court_polygon(local_rng, 5, radius, jitter=jitter, flat_south=True)
            nc = len(c_work)
            bi = min(range(nc), key=lambda i: (c_work[i][1] + c_work[(i + 1) % nc][1]) / 2.0)
            c_work = c_work[bi:] + c_work[:bi]
            cands = sorted(range(1, nc), key=lambda i: (abs(i - nc / 2.0), i))[:2]
            cands.sort(key=lambda idx: math.hypot(c_work[(idx + 1) % nc][0] - c_work[idx][0],
                                                 c_work[(idx + 1) % nc][1] - c_work[idx][1]),
                       reverse=True)
            h_edge = cands[0] if hall_pref == 0 else cands[1]
            dh_act = depth
            d_edge = [depth] * nc
            c_cells = [apothem] * nc
            v_curr = "none"
            drumless = set()      # a fallback ring has a drum on every corner
            inward_K = None       # ...and no re-entrant corner
            clipped_poly = G.clip_court(c_work, cell, cells=c_cells, convex=inward_K is None)
            bx1, by1, bx2, by2 = Polygon(clipped_poly).bounds
            span = max(bx2 - bx1, by2 - by1)
            if span > COURT_BOUNDS_CAP:
                sc = COURT_BOUNDS_CAP / span
                c_work = [[round(x * sc, 3), round(y * sc, 3)] for x, y in c_work]
                clipped_poly = G.clip_court(c_work, cell, cells=c_cells, convex=inward_K is None)

        s_edge = (h_edge + 1) % nc
        lodg_edges = [i for i in range(nc) if i not in (0, h_edge, s_edge)]
        lg_e = lodg_edges[int(lg_choice * len(lodg_edges))] if lodg_edges else 0

        # --- keep_drum: one vertex carries Berkeley's great round tower -----
        # The drum is twice the corner drums' radius and pushed into the court,
        # so the courtyard is CONCAVE around it. It takes NO roll of its own
        # (an extra draw desyncs every later roll): the vertex comes off the
        # ranking and hall_pref, and a seed that cannot seat one falls back.
        keep_K: int | None = None
        keep: dict | None = None
        if v_curr == "keep_drum":
            feasible: list[tuple[int, dict]] = []
            for k_i in _keep_vertices(c_work, nc, h_edge):
                parts = _keep_parts(c_work[k_i], c_work[(k_i - 1) % nc], c_work[(k_i + 1) % nc],
                                    depth, c_cells[k_i])
                if parts is not None:
                    feasible.append((k_i, parts))
                    if len(feasible) == 2:
                        break
            if not feasible:
                return None
            keep_K, keep = feasible[hall_pref] if hall_pref < len(feasible) else feasible[0]
            # the two flanking ranges start at the stations the keep leaves them
            c_cells[keep_K] = round(max(c_cells[keep_K], keep["stations"][0], keep["stations"][1]), 3)
            if cannot_build(c_work, c_cells, h_edge):
                return None     # the keep ate a range's last rooms
            try:
                clipped_poly = G.subtract_poly(
                    G.clip_court(c_work, cell, cells=c_cells, convex=False), keep["keep"])
            except Exception:
                return None

        def _vertex_key(i_v: int, z_v: int) -> str:
            """What stands at a vertex on storey z: a corner drum, or — at the
            keep's vertex — the keep lobby, so the gallery walk crosses the
            keep's neck and never the lord's chamber."""
            if i_v == keep_K:
                return f"keep_lobby_{z_v}"
            if i_v in drumless:           # the arc side's mitred Turn
                return f"turn_{i_v}_{z_v}"
            return f"drum{i_v}_{z_v}"

        # MIXED TOWERS: every vertex may carry its own shape. The choice is a
        # crc32 of the seed, not a roll, so the rest of the plan is untouched.
        # The keep's vertex and the arc's mitred Turns are never asked.
        t_mix = tower_mix
        if v_curr != "square_towers" and t_mix == "square":
            t_mix = "round"          # the fallback dropped square_towers
        style["tower_mix"] = t_mix
        style["tower_shape"] = "square" if t_mix == "square" else "round"

        def tower_kind(i_v: int) -> str:
            if t_mix != "mixed":
                return t_mix
            return ("round", "square", "octagon")[
                zlib.crc32(f"{seed}:tower:{i_v}".encode()) % 3]

        def _flush_cut(poly_in, i_v):
            """Cut a square or octagonal corner tower flush against the two
            range-end lines and the court chord, and give it a furnishing
            square. wedge_drum does this for itself; corner_square and
            corner_octagon hand back the whole shape."""
            sq = Polygon(poly_in)
            c = sq.centroid
            cx, cy = c.x, c.y
            vx, vy = float(c_work[i_v][0]), float(c_work[i_v][1])
            pv, nv = c_work[(i_v - 1) % nc], c_work[(i_v + 1) % nc]

            def unit_v(bx, by):
                dx, dy = bx - vx, by - vy
                n_ = math.hypot(dx, dy) or 1.0
                return dx / n_, dy / n_
            up = unit_v(float(pv[0]), float(pv[1]))
            un = unit_v(float(nv[0]), float(nv[1]))
            on = (un[1], -un[0])
            op = (-up[1], up[0])
            c_i = c_cells[i_v]
            ia = (vx + un[0] * c_i, vy + un[1] * c_i)
            ib = (vx + up[0] * c_i, vy + up[1] * c_i)
            big = 100.0

            def keep_side(p0, deg, inside_pt):
                hp = affinity.translate(affinity.rotate(sbox(-big, 0.0, big, big), deg, origin=(0, 0)),
                                        xoff=p0[0], yoff=p0[1])
                if not hp.contains(Point(*inside_pt)):
                    hp = affinity.translate(affinity.rotate(sbox(-big, -big, big, 0.0), deg, origin=(0, 0)),
                                            xoff=p0[0], yoff=p0[1])
                return hp
            sq = sq.intersection(keep_side(ia, math.degrees(math.atan2(on[1], on[0])), (cx, cy)))
            sq = sq.intersection(keep_side(ib, math.degrees(math.atan2(op[1], op[0])), (cx, cy)))
            sq = sq.intersection(keep_side(ia, math.degrees(math.atan2(ib[1] - ia[1], ib[0] - ia[0])), (cx, cy)))
            sq = _largest(sq)
            coords = list(sq.exterior.coords)[:-1]
            if not sq.exterior.is_ccw:
                coords = coords[::-1]
            poly_out = [[round(x, 3), round(y, 3)] for x, y in coords]
            c = sq.centroid
            best = [round(c.x - 1.0, 3), round(c.y - 1.0, 3), round(c.x + 1.0, 3), round(c.y + 1.0, 3)]
            for h in [x * 0.25 for x in range(4, 60)]:
                cand = sbox(c.x - h, c.y - h, c.x + h, c.y + h)
                if sq.buffer(0.02).contains(cand):
                    best = [round(c.x - h, 3), round(c.y - h, 3), round(c.x + h, 3), round(c.y + h, 3)]
                else:
                    break
            xs = [p[0] for p in poly_out]
            ys = [p[1] for p in poly_out]
            bb = [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]
            return poly_out, best, bb

        # --- TOWERS THAT BITE THE COURT -------------------------------------
        # The user, 2026-09-21: "they always poke out into the outside space
        # instead of the inside". About a third of the plain ROUND drums now
        # stand inward of their vertex, so two fifths of the circle is in the
        # yard: geometry.keep_drum at scale 1.0, the great tower's own shape
        # at a corner drum's size, docked to both ranges and subtracted from
        # the court ring exactly as the keep is. crc32, never a roll.
        # Only the vertices a keep may stand on (_keep_vertices): never the
        # gate's two, never the hall range's two. The cellar stair descends
        # from h_edge and there is no room at z -1 to re-hang the
        # undercroft's door on; the buttery sits in the OUTER half of the
        # service range's depth at h_edge + 1, and a drum at scale 1.0 docks
        # only the court-side metres, so the buttery would be left with no
        # wall at all and the kitchen law would put it 4 doors from the hall.
        bite_ok = set(_keep_vertices(c_work, nc, h_edge))
        bite_at: dict[int, tuple] = {}
        for i_b in range(nc):
            if i_b == keep_K or i_b in drumless or i_b not in bite_ok:
                continue
            if tower_kind(i_b) != "round":
                continue
            if zlib.crc32(f"{seed}:bite:{i_b}".encode()) % 100 >= 30:
                continue
            try:
                pb, stb = G.keep_drum(c_work[i_b], c_work[(i_b - 1) % nc], c_work[(i_b + 1) % nc],
                                      depth=depth, cell=c_cells[i_b], scale=1.0)
            except Exception:
                continue
            bite_at[i_b] = (pb, stb)
        if bite_at:
            saved_cells = list(c_cells)
            for i_b, (_pb, stb) in bite_at.items():
                c_cells[i_b] = round(max(c_cells[i_b], stb[0], stb[1]), 3)
            court_ok = not cannot_build(c_work, c_cells, h_edge)
            if court_ok:
                try:
                    base = G.clip_court(c_work, cell, cells=c_cells, convex=False)
                    if keep is not None:
                        base = G.subtract_poly(base, keep["keep"])
                    for _i_b, (pb, _st) in bite_at.items():
                        base = G.subtract_poly(base, pb)
                except Exception:
                    court_ok = False
            if court_ok:
                clipped_poly = base
            else:
                # the bites ate a range's last rooms, or pinched the ring:
                # this seed keeps its drums on their corners
                c_cells[:] = saved_cells
                bite_at = {}
        if os.environ.get("ENC_DEBUG"):
            print(f"[enc] {fort_id}: bites at {sorted(bite_at)} "
                  f"(allowed {sorted(bite_ok)}, h_edge={h_edge}, keep={keep_K}) "
                  f"depth={depth} apothem={apothem} cells={[round(c_, 2) for c_ in c_cells]}")

        d = _Draft()

        # Pre-calculate strips and drums
        strips: list[Strip] = []
        drum_shapes: list[tuple] = []
        tower_kinds: list[str] = []
        for i in range(nc):
            (x0, y0), (x1, y1) = c_work[i], c_work[(i + 1) % nc]
            ex, ey = x1 - x0, y1 - y0
            L = math.hypot(ex, ey)
            d_i = d_edge[i]
            st = Strip(key=f"r{i}", origin=(x0, y0), axis=(ex / L, ey / L), depth=d_i, run=(0.0, L), court_side=+1)
            strips.append(st)
            if i == keep_K:
                drum_shapes.append(None)   # the keep stands on this vertex, not a corner drum
                tower_kinds.append("keep")
                continue
            if i in drumless:
                poly, best, bb = _turn_shape(c_work[i], c_work[(i - 1) % nc], c_work[(i + 1) % nc],
                                             depth=depth, cell=c_cells[i],
                                             depth_prev=d_edge[(i - 1) % nc],
                                             depth_next=d_edge[i])
                drum_shapes.append((poly, best, bb))
                tower_kinds.append("turn")
                continue
            t_k = tower_kind(i)
            tower_kinds.append(t_k)
            if i in bite_at:
                poly = [list(p) for p in bite_at[i][0]]
                Pb = Polygon(poly)
                rect = _inscribed_box(Pb) or [round(v, 3) for v in Pb.bounds]
                xs_b = [p[0] for p in poly]
                ys_b = [p[1] for p in poly]
                drum_shapes.append((poly, rect,
                                    [round(min(xs_b), 3), round(min(ys_b), 3),
                                     round(max(xs_b), 3), round(max(ys_b), 3)]))
            elif t_k == "square":
                poly0, _rect, _yaw, _pivot = G.corner_square(
                    c_work[i], c_work[(i - 1) % nc], c_work[(i + 1) % nc],
                    depth=depth, cell=c_cells[i])
                drum_shapes.append(_flush_cut(poly0, i))
            elif t_k == "octagon":
                poly0, _rect, _yaw, _pivot = G.corner_octagon(
                    c_work[i], c_work[(i - 1) % nc], c_work[(i + 1) % nc],
                    depth=depth, cell=c_cells[i])
                drum_shapes.append(_flush_cut(poly0, i))
            else:
                poly, rect, bb = G.wedge_drum(c_work[i], c_work[(i - 1) % nc], c_work[(i + 1) % nc],
                                              depth=depth, cell=c_cells[i],
                                              depth_prev=d_edge[(i - 1) % nc],
                                              depth_next=d_edge[i])
                drum_shapes.append((poly, rect, bb))

        # 3. Courtyard Room
        cr = d.room("courtyard", "Courtyard", 0, tuple(Polygon(clipped_poly).bounds), "courtyard", "none")
        cr["poly"] = clipped_poly

        # 4. Stacked Drums on all storeys (or Turns at drumless corners)
        # A drum is a CHAMBER with a stair cell against its court chord, not a
        # stair from floor to floor: see _drum_parts. The cell keeps the key
        # drum{i}_{z}, so every door and stair hung on it below still lands.
        # The chambers themselves are dealt in section 8B, once the ranges
        # have taken what they need off the roster.
        drum_split: dict[int, dict] = {}
        # the castle's ONE great stair stands by the hall's screens; every
        # other tower keeps its newel
        flight_vertex = (h_edge + 1) % nc
        if flight_vertex == keep_K or flight_vertex in drumless:
            flight_vertex = h_edge
        t_idx = 0
        for i in range(nc):
            if drum_shapes[i] is None:   # the keep's vertex: its own stack, section 6E
                continue
            poly, rect, _bb = drum_shapes[i]
            if i in drumless:
                turn_nm = f"{ORDINALS[t_idx % len(ORDINALS)]} Turn"
                t_idx += 1
                t0 = d.room(f"turn_{i}_0", turn_nm, 0, tuple(rect), "mural_passage", "none")
                t0["poly"] = poly

                t1 = d.room(f"turn_{i}_1", turn_nm, 1, tuple(rect), "mural_passage", "none")
                t1["poly"] = poly

                if sp_curr == 3:
                    t2 = d.room(f"turn_{i}_2", turn_nm, 2, tuple(rect), "mural_passage", "none")
                    t2["poly"] = poly
            else:
                split = _drum_parts(poly, c_work[i], c_work[(i - 1) % nc],
                                    c_work[(i + 1) % nc], c_cells[i],
                                    flight=(i == flight_vertex))
                if split is None:
                    # too small to hold a chamber beside its stair: a plain
                    # stair tower, exactly as before
                    s_rect, s_poly = tuple(rect), poly
                    nm0, nm1, nm2 = "Corner Tower", "Stair Tower", "Upper Stair Tower"
                else:
                    drum_split[i] = split
                    s_rect = tuple(split["stair_rect"])
                    s_poly = [list(p) for p in split["stair_poly"]]
                    nm0 = nm1 = nm2 = f"{ORDINALS[i % len(ORDINALS)]} Tower Stair"
                    if split.get("flight"):
                        nm0 = nm1 = nm2 = "The Great Stair"

                # a slab cut four metres deep off the court chord is a real
                # straight flight, and only this archetype knows that: emit
                # would otherwise call every poly stair a newel
                s_kind = "straight" if (split and split.get("flight")) else None

                d0 = d.room(f"drum{i}_0", nm0, 0, s_rect, "stairs", "none")
                d0["poly"] = [list(p) for p in s_poly]
                d.door(f"drum{i}_0", "courtyard")

                d1 = d.room(f"drum{i}_1", nm1, 1, s_rect, "stairs", "none")
                d1["poly"] = [list(p) for p in s_poly]
                d.stairs.append([f"drum{i}_0", f"drum{i}_1"])

                if s_kind:
                    d0["stair_kind"] = d1["stair_kind"] = s_kind

                if sp_curr == 3:
                    d2 = d.room(f"drum{i}_2", nm2, 2, s_rect, "stairs", "none")
                    d2["poly"] = [list(p) for p in s_poly]
                    d.stairs.append([f"drum{i}_1", f"drum{i}_2"])
                    if s_kind:
                        d2["stair_kind"] = s_kind

        # Undercroft cellar stairs under drum_hall — the SAME cell as
        # drum{h_edge}_0 above it (the stair-pair audit compares rect and poly)
        poly_h, rect_h, _ = drum_shapes[h_edge]
        sp_h = drum_split.get(h_edge)
        sub_rect = tuple(sp_h["stair_rect"]) if sp_h else tuple(rect_h)
        sub_poly = [list(p) for p in (sp_h["stair_poly"] if sp_h else poly_h)]
        d_sub = d.room(f"drum{h_edge}_sub", "Cellar Stairs", -1, sub_rect, "stairs", "none")
        d_sub["poly"] = sub_poly
        d.stairs.append([f"drum{h_edge}_0", f"drum{h_edge}_sub"])

        # 5. Roster Preparation
        garrison = list(garrison_req["owners"]) if garrison_req else []
        bunks = max(2, (len(garrison) + 1) // 2)
        chamber_queue: list[dict] = [c for c in chambers_req if c.get("owners")] + list(dorms_req) + [c for c in chambers_req if not c.get("owners")]
        th_i = [0]
        seen_nms: set[str] = set()

        def _sw(kind_: str, floor_: float) -> float:
            """A state room's width in a range of the ring's own depth: its
            tier's area (strips.STATE_ROOM_AREA) over that depth, never less
            than it always asked for."""
            # capped: a ring's run is finite and the bakehouse at the end of
            # the queue must still be built (tier 5 seed 12 lost three
            # essentials to an uncapped chapel)
            return round(max(floor_, min(state_run(kind_, tier, depth, LODGING_AREA),
                                         floor_ + 0.55 * depth)), 2)

        essential_queue: list[tuple[str, str, str, float, Any]] = [
            ("chapel", "Chapel", "chapel", _sw("chapel", 5.0), {}),
            ("servant_dorm", "Servants' Dormitory", "servant_dorm", 4.5, {"beds": [("Cot", 4)], "privacy": 1}),
            ("wardrobe", "Wardrobe", "wardrobe", 3.2, {}),
            ("counting", "Counting House", "counting", 3.0, {}),
        ]
        if tier >= 4:
            essential_queue.extend([
                ("great_chamber", "The Great Chamber", "great_chamber",
                 _sw("great_chamber", 4.8), {"fancy": 2}),
                ("state_chamber", "State Bedchamber", "state_chamber",
                 _sw("state_chamber", 4.8), {"fancy": 2}),
                ("library", "The Library", "library", 5.0, {}),
                ("armoury", "Armoury", "armoury", 3.4, {}),
                ("mews", "Mews", "mews", 3.4, {}),
                ("laundry", "Laundry", "laundry", 3.4, {}),
                ("bakehouse", "Bakehouse", "bakehouse", 3.6, {}),
                ("brewhouse", "Brewhouse", "brewhouse", 3.6, {}),
            ])
            if v_curr == "bare_curtain":
                essential_queue.append(("antechamber", "The Antechamber", "antechamber", 3.4, {}))

        edge_rooms: dict[int, set[str]] = {i: set() for i in range(nc)}

        # 6A. Gate Range (Edge 0) — THE GATEHOUSE
        # The gate used to be dead-centre on the south edge with porter,
        # passage, guard room and gaol always in that one order, so every
        # enclosure in the realm was entered the same way. Three crc32 gates
        # (never a roll: the draw count is law) now vary it — the passage
        # slides up to a third of the edge either way, two thirds of rings
        # keep the flat wall while the rest carry a TWIN-TOWERED gatehouse,
        # and the porter's side and the guard's side may swap. Every key is
        # still laid: gate_passage, porter_lodge, guard_room, gaol, barracks.
        st0 = strips[0]
        u0_gate, u1_gate = c_cells[0], st0.length - c_cells[1]
        run_gate = u1_gate - u0_gate
        w_gate = 3.2
        # the twin towers stand PROUD of the wall: their ground is outside the
        # range's own depth (v < -depth), so they take no run from it and
        # nothing on the upper storeys stands over them
        t_w, t_proj, t_stair = 6.0, 5.0, 2.2
        twin = twin_gate and run_gate >= 2.0 * (t_w + 0.5) + w_gate
        mid_gate = (u0_gate + u1_gate) / 2.0
        if gate_shift:
            # never so far that a side cannot seat what stands on it -- a
            # tower where the gatehouse is twin-towered, the porter's lodge
            # and the guard room where it is not
            need = (t_w + 0.5) if twin else 4.9
            slack = max(0.0, (run_gate - w_gate) / 2.0 - need)
            mid_gate += max(-slack, min(slack, gate_slide * run_gate))
        gp0, gp1 = mid_gate - w_gate / 2.0, mid_gate + w_gate / 2.0
        if os.environ.get("ENC_DEBUG"):
            print(f"[enc] gate: rolled_twin={twin_gate} built={twin} run={run_gate:.1f} "
                  f"u0={u0_gate:.1f} u1={u1_gate:.1f} gp=({gp0:.1f},{gp1:.1f})")
        gate_v_out = -(depth + t_proj) if twin else -depth

        f_gp = st0.room_fields(gp0, gate_v_out, gp1, 0.0)
        d.room("gate_passage", "Gate Passage", 0, tuple(f_gp["rect"]), "gate_passage", "none")
        d.door("gate_passage", "courtyard")
        edge_rooms[0].add("gate_passage")

        entrance = {
            "room": "gate_passage",
            "x": round((f_gp["rect"][0] + f_gp["rect"][2]) / 2.0, 3),
            "y": round(f_gp["rect"][1], 3),
        }

        barracks_placed = False
        gate_towers: list[list[float]] = []      # massing bboxes

        def _porter_group(ua: float, ub: float, near_lo: bool) -> None:
            """The porter's lodge, and the barracks behind it where the
            segment is long enough. ``near_lo``: the gate passage is at
            ``ua``, so the porter sits at that end and watches it."""
            nonlocal barracks_placed
            if ub - ua >= 6.8:
                if near_lo:
                    p0, p1, b0, b1 = ua, ua + 3.4, ua + 3.4, ub
                else:
                    p0, p1, b0, b1 = ub - 3.4, ub, ua, ub - 3.4
                f_bar = st0.room_fields(b0, -depth, b1, 0.0)
                d.room("barracks", "Garrison Barracks", 0, tuple(f_bar["rect"]), "barracks", "court",
                       beds=[("Bunk Bed", max(1, bunks - 4))], owners=garrison[8:], privacy=1)
                d.door("barracks", "courtyard")
                edge_rooms[0].add("barracks")
                barracks_placed = True
            else:
                p0, p1 = ua, ub
            f_port = st0.room_fields(p0, -depth, p1, 0.0)
            d.room("porter_lodge", "Porter's Lodge", 0, tuple(f_port["rect"]), "porter_lodge", "court")
            d.door("porter_lodge", "courtyard")
            d.door("gate_passage", "porter_lodge")
            edge_rooms[0].add("porter_lodge")

        def _guard_group(ua: float, ub: float, near_lo: bool) -> None:
            """The guard room on the passage and the gaol beyond it; where the
            segment is short the two stack across the range's depth instead."""
            if ub - ua >= 6.4:
                if near_lo:
                    g0, g1, j0, j1 = ua, ua + 3.2, ua + 3.2, ub
                else:
                    g0, g1, j0, j1 = ub - 3.2, ub, ua, ub - 3.2
                f_grd = st0.room_fields(g0, -depth, g1, 0.0)
                d.room("guard_room", "Guard Room", 0, tuple(f_grd["rect"]), "guard_room", "court",
                       beds=[("Bunk Bed", min(bunks, 4))], owners=garrison[:8], privacy=1)
                d.door("guard_room", "courtyard")
                d.door("gate_passage", "guard_room")
                edge_rooms[0].add("guard_room")

                f_gaol = st0.room_fields(j0, -depth, j1, 0.0)
                d.room("gaol", "Gaol", 0, tuple(f_gaol["rect"]), "gaol", "none", privacy=2)
                d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
                edge_rooms[0].add("gaol")
            else:
                f_gaol = st0.room_fields(ua, -depth, ub, -depth / 2.0)
                d.room("gaol", "Gaol", 0, tuple(f_gaol["rect"]), "gaol", "none", privacy=2)
                edge_rooms[0].add("gaol")

                f_grd = st0.room_fields(ua, -depth / 2.0, ub, 0.0)
                d.room("guard_room", "Guard Room", 0, tuple(f_grd["rect"]), "guard_room", "court",
                       beds=[("Bunk Bed", min(bunks, 4))], owners=garrison[:8], privacy=1)
                d.door("guard_room", "courtyard")
                d.door("gate_passage", "guard_room")
                d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
                edge_rooms[0].add("guard_room")

        def _gate_drum(side: str, tu0: float, stair_at_hi: bool, chamber: tuple) -> None:
            """One tower of the twin gatehouse: a stair cell against the
            passage and a chamber beside it, stacked to the wall walk. The
            chamber is the porter's lodge or the guard room, so the keys the
            rest of the plan resolves are laid here instead of in the range.
            The tower's rooms are rects in the strip's frame; only the
            MASSING knows whether it reads as a drum or a square."""
            c_key, c_name, c_kind, c_extra = chamber
            s_lo = tu0 + t_w - t_stair if stair_at_hi else tu0
            s_hi = s_lo + t_stair
            ch_lo, ch_hi = ((tu0, s_lo) if stair_at_hi else (s_hi, tu0 + t_w))
            v_out, v_in = -(depth + t_proj), -depth
            f_ch = st0.room_fields(ch_lo, v_out, ch_hi, v_in)
            d.room(c_key, c_name, 0, tuple(f_ch["rect"]), c_kind, "outer", **c_extra)
            for z_t in ((0, 1, 2) if sp_curr == 3 else (0, 1)):
                s_key = f"gate_tower_{side}_{z_t}"
                f_st = st0.room_fields(s_lo, v_out, s_hi, v_in)
                d.room(s_key, f"{'West' if side == 'w' else 'East'} Gate Tower Stair",
                       z_t, tuple(f_st["rect"]), "stairs", "none")
                if z_t == 0:
                    d.door(s_key, "gate_passage")
                    d.door(s_key, c_key)
                else:
                    d.stairs.append([f"gate_tower_{side}_{z_t - 1}", s_key])
                    u_key = f"gate_tower_{side}_room_{z_t}"
                    f_u = st0.room_fields(ch_lo, v_out, ch_hi, v_in)
                    th_n = themes[th_i[0] % len(themes)]
                    th_i[0] += 1
                    d.room(u_key, f"The {th_n} Tower Room", z_t, tuple(f_u["rect"]),
                           "guest_chamber", "outer", beds=[("Bed", 1)], reserved=True, privacy=2)
                    d.door(s_key, u_key)
            # NOT in edge_rooms: that set is the RANGE's massing bbox and the
            # towers stand outside the range's depth. They mass themselves.
            f_bb = st0.room_fields(tu0, v_out, tu0 + t_w, v_in)
            gate_towers.append(list(f_bb["rect"]))

        porter_first = not gate_flip      # the porter's side is the west one
        if twin:
            # the two drums take the porter and the guard out of the range
            w_chamber = ("porter_lodge", "Porter's Lodge", "porter_lodge", {})
            e_chamber = ("guard_room", "Guard Room", "guard_room",
                         {"beds": [("Bunk Bed", min(bunks, 4))], "owners": garrison[:8],
                          "privacy": 1})
            if not porter_first:
                w_chamber, e_chamber = e_chamber, w_chamber
            _gate_drum("w", gp0 - t_w, True, w_chamber)
            _gate_drum("e", gp1, False, e_chamber)

            # the range behind them: the gaol against the guard's tower, the
            # barracks on the other side, and lodging cells for the rest
            guard_lo = (gp1, u1_gate) if porter_first else (u0_gate, gp0)
            other_lo = (u0_gate, gp0) if porter_first else (gp1, u1_gate)
            # the gaol sits on the tower's whole footprint, so it shares the
            # guard room's back wall for its full width and the locked door
            # has somewhere to hang
            j_w = min(t_w, guard_lo[1] - guard_lo[0])
            j0 = guard_lo[0] if porter_first else guard_lo[1] - j_w
            j1 = j0 + j_w
            # whatever is left of the guard's side is range, not a gap: it is
            # cut into cells, or folded back into the gaol when it is too
            # short to seat one
            rest = (j1, guard_lo[1]) if porter_first else (guard_lo[0], j0)
            mw_gt, pw_gt = _cell_widths(depth)
            spans_g = partition_spans(rest[0], rest[1], min_w=mw_gt, pref_w=pw_gt)
            if not spans_g:
                j0, j1 = guard_lo[0], guard_lo[1]
            f_gaol = st0.room_fields(j0, -depth, j1, 0.0)
            d.room("gaol", "Gaol", 0, tuple(f_gaol["rect"]), "gaol", "none", privacy=2)
            d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
            edge_rooms[0].add("gaol")

            if (other_lo[1] - other_lo[0]) >= 4.2:
                f_bar = st0.room_fields(other_lo[0], -depth, other_lo[1], 0.0)
                d.room("barracks", "Garrison Barracks", 0, tuple(f_bar["rect"]), "barracks", "court",
                       beds=[("Bunk Bed", max(1, bunks - 4))], owners=garrison[8:], privacy=1)
                d.door("barracks", "courtyard")
                edge_rooms[0].add("barracks")
                barracks_placed = True

            for ci, (ca, cb) in enumerate(spans_g):
                key = f"gate_cell_{ci}"
                req = chamber_queue.pop(0) if chamber_queue else None
                if req:
                    nm_c = _chamber_name(req, names, themes, th_i, seen_nms)
                    kind_c = _room_role(req["kind"])
                    beds_c = [tuple(b) for b in req.get("beds", [])]
                    owners_c = list(req.get("owners", []))
                    cradles_c = int(req.get("cradles", 0) or 0)
                    reserved_c = False
                else:
                    th_n = themes[th_i[0] % len(themes)]
                    th_i[0] += 1
                    nm_c, kind_c = f"The {th_n} Room", "lodging"
                    beds_c, owners_c, cradles_c, reserved_c = [("Bed", 1)], [], 0, True
                f_c = st0.room_fields(ca, -depth, cb, 0.0)
                d.room(key, nm_c, 0, tuple(f_c["rect"]), kind_c, "court",
                       beds=beds_c, owners=owners_c, reserved=reserved_c,
                       cradles=cradles_c, privacy=2)
                d.door(key, "courtyard")
                edge_rooms[0].add(key)
        elif porter_first:
            _porter_group(u0_gate, gp0, near_lo=False)
            _guard_group(gp1, u1_gate, near_lo=True)
        else:
            _guard_group(u0_gate, gp0, near_lo=False)
            _porter_group(gp1, u1_gate, near_lo=True)

        # 6B. Hall Range (Edge h_edge)
        st_hall = strips[h_edge]
        u0_h, u1_h = c_cells[h_edge], st_hall.length - c_cells[(h_edge + 1) % nc]
        screens_w = 2.2
        u_scr0 = u1_h - screens_w
        next_drum_hall = (h_edge + 1) % nc
        hall_drum_target = f"turn_{next_drum_hall}_0" if next_drum_hall in drumless else f"drum{next_drum_hall}_0"

        f_scr = st_hall.room_fields(u_scr0, -dh_act, u1_h, 0.0)
        r_scr = d.room("screens", "Screens Passage", 0, tuple(f_scr["rect"]), "mural_passage", "none")
        r_scr.update({k: v for k, v in f_scr.items() if k != "rect"})
        d.door("screens", "courtyard")
        d.door("screens", hall_drum_target)
        edge_rooms[h_edge].add("screens")

        if v_curr == "bare_curtain" and not barracks_placed:
            essential_queue.insert(0, ("barracks", "Garrison Barracks", "barracks", 4.5, {"beds": [("Bunk Bed", max(1, bunks - 4))], "owners": garrison[8:], "privacy": 1}))
            barracks_placed = True

        cur_h = u0_h
        if v_curr == "bare_curtain" and (u_scr0 - u0_h) >= 16.5:
            target_hall_w = 11.5
            u_hall_start = u_scr0 - target_hall_w
            while essential_queue:
                k, nm, kind, w_req, extra = essential_queue[0]
                w_use = _law_w(kind, w_req, dh_act)
                if (u_hall_start - cur_h) < w_use:
                    break
                essential_queue.pop(0)
                f_e = st_hall.room_fields(cur_h, -dh_act, cur_h + w_use, 0.0)
                r_e = d.room(k, nm, 0, tuple(f_e["rect"]), kind, "court", **extra)
                r_e.update({k_: v_ for k_, v_ in f_e.items() if k_ != "rect"})
                d.door(k, "courtyard")
                edge_rooms[h_edge].add(k)
                cur_h += w_use

        hall_u0 = cur_h
        # THE HALL IS SIZED BY TIER (strips.STATE_ROOM_AREA: 150 m^2 at tier
        # 1, 320 at tier 5, and never under 1.4 lodgings). A ring's edge is
        # only so long, so what the RUN cannot give the hall takes by
        # standing PROUD of the range on its outer side — the user, shown a
        # tier-3 enclosure whose hall was smaller than a guest chamber:
        # *"if it causes it to jut out of the side of the wing into the
        # exterior or into the courtyard, that's ok"*.
        hall_proj = state_project("great_hall", tier, dh_act, u_scr0 - cur_h,
                                  LODGING_AREA,
                                  max_proj=HALL_PROJ_CAP + 2.0 * max(0, tier - 3))
        # ...AND HALF OF THEM STAND INTO THE YARD INSTEAD. The other half of
        # the same sentence: a hall bay that breaks the court line is the
        # thing a visitor sees first at Kenilworth or at Raglan, and a ring
        # whose every hall bulges outward reads the same from seed to seed.
        # At even odds the block runs the other way across the range's court
        # face and the court is CUT BACK round it, exactly as it is round the
        # keep's bite -- but only while the court keeps three fifths of its
        # ground and the bay stands on court and on nothing else (a drum that
        # bites the court here, or the keep, keeps its hall outside).
        hall_in = False
        if hall_proj > 0.01 and zlib.crc32(f"{seed}:hallbay".encode()) % 2 == 0:
            bay = Polygon(_strip_quad(st_hall, cur_h, 0.0, u_scr0, hall_proj))
            court_p = Polygon(clipped_poly)
            if (bay.difference(court_p).area < 0.05
                    and court_p.area - bay.area >= HALL_BAY_COURT_KEEP * court_p.area):
                # cut with the WHOLE hall block, not with the bay alone: the
                # bay's base line and the court's own edge agree only to the
                # millimetre they were rounded to, and a half-millimetre
                # sliver between them is a HOLE, which subtract_poly refuses.
                # The block's other half lies in the range, outside the court,
                # and takes nothing away that was not already masonry.
                cutter = _strip_quad(st_hall, cur_h, -dh_act, u_scr0, hall_proj)
                try:
                    cut = G.subtract_poly(clipped_poly, cutter)
                except Exception as _exc:
                    cut = None
                    if os.environ.get("ENC_DEBUG"):
                        print(f"[enc] {fort_id}: bay cut refused: {_exc}")
                if cut is not None:
                    clipped_poly = cut
                    cr["poly"] = clipped_poly
                    cr["rect"] = [round(v, 3) for v in Polygon(clipped_poly).bounds]
                    hall_in = True
        if os.environ.get("ENC_DEBUG"):
            print(f"[enc] {fort_id}: hall_proj={hall_proj} hall_in={hall_in}")
        if hall_in:
            f_hall = st_hall.room_fields(cur_h, -dh_act, u_scr0, hall_proj)
        else:
            f_hall = st_hall.room_fields(cur_h, -(dh_act + hall_proj), u_scr0, 0.0)
        r_hall = d.room("great_hall", "Great Hall", 0, tuple(f_hall["rect"]), "great_hall", "both", fancy=2)
        r_hall.update({k: v for k, v in f_hall.items() if k != "rect"})
        d.door("great_hall", "screens")
        edge_rooms[h_edge].add("great_hall")

        # 6B2. THE DOUBLE-BANKED HALL RANGE (tiers 4-5, and the hall_block at
        # tier 3). One room deep, the hall range is a wall with a hall in it
        # and the yard dwarfs it. A great castle's hall range was two rooms
        # deep with a service passage running between them: the hall and its
        # state rooms on the court, the service and lodging rooms behind, and
        # a back stair at the screens' end serving every storey of the outer
        # bank. The court keeps its size, so the ring reads denser against it.
        # Only where the roster still has rooms to put in it.
        bank_pass, bank_d, bank_stair_w = 2.2, depth, 2.6
        v_pass1, v_pass0 = -dh_act, -(dh_act + bank_pass)
        v_bank0 = v_pass0 - bank_d
        bank_u1 = u1_h - bank_stair_w
        # a hall standing proud of the range is where the outer bank would
        # go: a castle has one or the other, and the grand hall wins
        hall_bank = ((tier >= 4 or v_curr == "hall_block")
                     and hall_proj <= 0.01
                     and (len(essential_queue) + len(chamber_queue)) >= 4
                     and (bank_u1 - u0_h) >= 6.0)

        def _lay_bank(z_b: int) -> None:
            """The outer bank, its spine and its back stair on one storey."""
            sp_key = f"hall_spine_{z_b}"
            sp_name = ("Hall Service Passage" if z_b == 0
                       else f"{ORDINALS[z_b % len(ORDINALS)]} Back Passage")
            f_sp = st_hall.room_fields(u0_h, v_pass0, bank_u1, v_pass1)
            r_sp = d.room(sp_key, sp_name, z_b, tuple(f_sp["rect"]), "mural_passage", "none")
            r_sp.update({k_: v_ for k_, v_ in f_sp.items() if k_ != "rect"})
            edge_rooms[h_edge].add(sp_key)

            stk = f"hall_bank_stair_{z_b}"
            f_stk = st_hall.room_fields(bank_u1, v_pass0, u1_h, v_pass1)
            r_stk = d.room(stk, "The Back Stair", z_b, tuple(f_stk["rect"]), "stairs", "none")
            r_stk.update({k_: v_ for k_, v_ in f_stk.items() if k_ != "rect"})
            d.door(stk, sp_key)
            if z_b == 0:
                d.door(stk, "screens")      # the service way in, off the screens
            else:
                d.stairs.append([f"hall_bank_stair_{z_b - 1}", stk])
            edge_rooms[h_edge].add(stk)

            mw_b, pw_b = _cell_widths(bank_d)
            for bi, (ba, bb) in enumerate(partition_spans(u0_h, u1_h,
                                                          min_w=mw_b, pref_w=pw_b)):
                key = f"bank_{z_b}_{bi}"
                f_b = st_hall.room_fields(ba, v_bank0, bb, v_pass0)
                nm_b = kind_b = None
                extra_b: dict = {}
                if z_b == 0 and essential_queue:
                    e_k, e_nm, e_kind, _e_w, e_extra = essential_queue.pop(0)
                    key, nm_b, kind_b, extra_b = e_k, e_nm, e_kind, dict(e_extra)
                else:
                    req = chamber_queue.pop(0) if chamber_queue else None
                    if req:
                        nm_b = _chamber_name(req, names, themes, th_i, seen_nms)
                        kind_b = _room_role(req["kind"])
                        extra_b = {"beds": [tuple(b_) for b_ in req.get("beds", [])],
                                   "owners": list(req.get("owners", [])),
                                   "cradles": int(req.get("cradles", 0) or 0),
                                   "privacy": 2}
                    else:
                        th_b = themes[th_i[0] % len(themes)]
                        th_i[0] += 1
                        nm_b = f"The {th_b} Room"
                        kind_b = "lodging" if z_b == 0 else "guest_chamber"
                        extra_b = {"beds": [("Bed", 1)], "reserved": True, "privacy": 2}
                r_b = d.room(key, nm_b, z_b, tuple(f_b["rect"]), kind_b, "outer", **extra_b)
                r_b.update({k_: v_ for k_, v_ in f_b.items() if k_ != "rect"})
                d.door(key, sp_key)
                edge_rooms[h_edge].add(key)

        if hall_bank:
            _lay_bank(0)

        # 6C. Service Range (Edge s_edge)
        st_svc = strips[s_edge]
        u0_s, u1_s = c_cells[s_edge], st_svc.length - c_cells[(s_edge + 1) % nc]
        cur_u = u0_s

        w_bp = 3.0
        f_but = st_svc.room_fields(cur_u, -depth, cur_u + w_bp, -depth / 2.0)
        r_but = d.room("buttery", "Buttery", 0, tuple(f_but["rect"]), "buttery", "outer")
        r_but.update({k: v for k, v in f_but.items() if k != "rect"})
        d.door(hall_drum_target, "buttery")
        edge_rooms[s_edge].add("buttery")

        f_pan = st_svc.room_fields(cur_u, -depth / 2.0, cur_u + w_bp, 0.0)
        r_pan = d.room("pantry", "Pantry", 0, tuple(f_pan["rect"]), "pantry", "court")
        r_pan.update({k: v for k, v in f_pan.items() if k != "rect"})
        d.door(hall_drum_target, "pantry")
        d.door("pantry", "courtyard")
        d.door("buttery", "pantry")
        edge_rooms[s_edge].add("pantry")
        cur_u += w_bp

        w_kit = 3.6
        f_kit = st_svc.room_fields(cur_u, -depth, cur_u + w_kit, 0.0)
        r_kit = d.room("kitchen", "Kitchen", 0, tuple(f_kit["rect"]), "kitchen", "court", fancy=1)
        r_kit.update({k: v for k, v in f_kit.items() if k != "rect"})
        d.door("kitchen", "courtyard")
        d.door("kitchen", "buttery")
        d.door("kitchen", "pantry")
        edge_rooms[s_edge].add("kitchen")
        cur_u += w_kit

        rem_s = u1_s - cur_u
        if rem_s >= 5.8:
            w_srv = 2.9
            f_srv = st_svc.room_fields(cur_u, -depth, cur_u + w_srv, 0.0)
            r_srv = d.room("servery", "Servery", 0, tuple(f_srv["rect"]), "servery", "court")
            r_srv.update({k: v for k, v in f_srv.items() if k != "rect"})
            d.door("servery", "courtyard")
            d.door("kitchen", "servery")
            edge_rooms[s_edge].add("servery")
            cur_u += w_srv

            if v_curr == "bare_curtain":
                rem_lar = u1_s - cur_u
                w_lar = 3.2 if rem_lar >= 6.4 else rem_lar
                u_lar_start = cur_u
                f_lar = st_svc.room_fields(cur_u, -depth, cur_u + w_lar, 0.0)
                r_lar = d.room("larder", "Larder", 0, tuple(f_lar["rect"]), "larder", "court")
                r_lar.update({k: v for k, v in f_lar.items() if k != "rect"})
                d.door("larder", "courtyard")
                d.door("servery", "larder")
                edge_rooms[s_edge].add("larder")
                cur_u += w_lar

                last_room = r_lar
                last_u0 = u_lar_start

                if not barracks_placed and (u1_s - cur_u) >= 4.5:
                    w_bar = 4.5
                    f_bar = st_svc.room_fields(cur_u, -depth, cur_u + w_bar, 0.0)
                    r_bar = d.room("barracks", "Garrison Barracks", 0, tuple(f_bar["rect"]), "barracks", "court",
                                   beds=[("Bunk Bed", max(1, bunks - 4))], owners=garrison[8:], privacy=1)
                    r_bar.update({k: v for k, v in f_bar.items() if k != "rect"})
                    d.door("barracks", "courtyard")
                    edge_rooms[s_edge].add("barracks")
                    last_room = r_bar
                    last_u0 = cur_u
                    cur_u += w_bar
                    barracks_placed = True

                while essential_queue:
                    k, nm, kind, w_req, extra = essential_queue[0]
                    w_use = _law_w(kind, w_req, depth)
                    if (u1_s - cur_u) < w_use:
                        break
                    essential_queue.pop(0)

                    f_e = st_svc.room_fields(cur_u, -depth, cur_u + w_use, 0.0)
                    r_e = d.room(k, nm, 0, tuple(f_e["rect"]), kind, "court", **extra)
                    r_e.update({k_: v_ for k_, v_ in f_e.items() if k_ != "rect"})
                    d.door(k, "courtyard")
                    edge_rooms[s_edge].add(k)
                    last_room = r_e
                    last_u0 = cur_u
                    cur_u += w_use

                mw_s, pw_s = _cell_widths(depth)
                spans = partition_spans(cur_u, u1_s, min_w=mw_s, pref_w=pw_s,
                                        prev_u0=last_u0)
                first_span = 0
                if spans and last_room is not None and abs(spans[0][0] - last_u0) < 1e-6:
                    # the tail was folded back into the room already laid
                    ca, cb = spans[0]
                    f_x = st_svc.room_fields(ca, -depth, cb, 0.0)
                    last_room["rect"] = tuple(f_x["rect"])
                    last_room.update({k_: v_ for k_, v_ in f_x.items() if k_ != "rect"})
                    first_span = 1
                if spans:
                    for cell_i, (ca, cb) in enumerate(spans[first_span:], start=first_span):
                        f_cell = st_svc.room_fields(ca, -depth, cb, 0.0)
                        req = chamber_queue.pop(0) if chamber_queue else None
                        key = f"svc_cell_{cell_i}"
                        if req:
                            nm = _chamber_name(req, names, themes, th_i, seen_nms)
                            kind = _room_role(req["kind"])
                            beds = [tuple(b) for b in req.get("beds", [])]
                            owners = list(req.get("owners", []))
                            cradles = int(req.get("cradles", 0) or 0)
                            reserved = False
                        else:
                            th = themes[th_i[0] % len(themes)]
                            th_i[0] += 1
                            nm = f"The {th} Room"
                            kind = "lodging"
                            beds = [("Bed", 1)]
                            owners = []
                            cradles = 0
                            reserved = True

                        r_cell = d.room(key, nm, 0, tuple(f_cell["rect"]), kind, "court",
                                        beds=beds, owners=owners, reserved=reserved, cradles=cradles, privacy=2)
                        r_cell.update({k: v for k, v in f_cell.items() if k != "rect"})
                        d.door(key, "courtyard")
                        edge_rooms[s_edge].add(key)
                    cur_u = spans[-1][1]
                elif cur_u < u1_s:
                    f_exp = st_svc.room_fields(last_u0, -depth, u1_s, 0.0)
                    last_room["rect"] = tuple(f_exp["rect"])
                    last_room.update({k: v for k, v in f_exp.items() if k != "rect"})
                    cur_u = u1_s
            else:
                f_lar = st_svc.room_fields(cur_u, -depth, u1_s, 0.0)
                r_lar = d.room("larder", "Larder", 0, tuple(f_lar["rect"]), "larder", "court")
                r_lar.update({k: v for k, v in f_lar.items() if k != "rect"})
                d.door("larder", "courtyard")
                d.door("servery", "larder")
                if (s_edge + 1) % nc in drumless:
                    d.door(f"turn_{(s_edge + 1) % nc}_0", "larder")
                edge_rooms[s_edge].add("larder")
        else:
            f_lar = st_svc.room_fields(cur_u, -depth, u1_s, -depth / 2.0)
            r_lar = d.room("larder", "Larder", 0, tuple(f_lar["rect"]), "larder", "outer")
            r_lar.update({k: v for k, v in f_lar.items() if k != "rect"})
            d.door("kitchen", "larder")
            if (s_edge + 1) % nc in drumless:
                d.door(f"turn_{(s_edge + 1) % nc}_0", "larder")
            edge_rooms[s_edge].add("larder")

            f_srv = st_svc.room_fields(cur_u, -depth / 2.0, u1_s, 0.0)
            r_srv = d.room("servery", "Servery", 0, tuple(f_srv["rect"]), "servery", "court")
            r_srv.update({k: v for k, v in f_srv.items() if k != "rect"})
            d.door("servery", "courtyard")
            d.door("kitchen", "servery")
            d.door("servery", "larder")
            edge_rooms[s_edge].add("servery")

        # 6D. Lodging Ranges on z0
        if v_curr != "bare_curtain":
            for edge_idx in lodg_edges:
                st_l = strips[edge_idx]
                u0_l, u1_l = c_cells[edge_idx], st_l.length - c_cells[(edge_idx + 1) % nc]
                cur_l = u0_l
                first_lodg_room = True
                # the room laid last on this range and where it begins: a run
                # too short to seat a cell of its own is folded back into it
                # rather than left as an unbuilt gap (strips.partition_spans)
                last_l_room: dict | None = None
                last_l_u0: float | None = None

                if not barracks_placed:
                    w_bar = 4.5
                    f_bar = st_l.room_fields(cur_l, -depth, cur_l + w_bar, 0.0)
                    r_bar = d.room("barracks", "Garrison Barracks", 0, tuple(f_bar["rect"]), "barracks", "court",
                                   beds=[("Bunk Bed", max(1, bunks - 4))], owners=garrison[8:], privacy=1)
                    r_bar.update({k: v for k, v in f_bar.items() if k != "rect"})
                    d.door("barracks", "courtyard")
                    if edge_idx in drumless and first_lodg_room:
                        d.door(f"turn_{edge_idx}_0", "barracks")
                        first_lodg_room = False
                    edge_rooms[edge_idx].add("barracks")
                    last_l_room, last_l_u0 = r_bar, cur_l
                    cur_l += w_bar
                    barracks_placed = True

                while essential_queue:
                    k, nm, kind, w_req, extra = essential_queue[0]
                    w_use = _law_w(kind, w_req, d_edge[edge_idx])
                    if (u1_l - cur_l) < w_use:
                        break
                    essential_queue.pop(0)

                    f_e = st_l.room_fields(cur_l, -depth, cur_l + w_use, 0.0)
                    r_e = d.room(k, nm, 0, tuple(f_e["rect"]), kind, "court", **extra)
                    r_e.update({k_: v_ for k_, v_ in f_e.items() if k_ != "rect"})
                    d.door(k, "courtyard")
                    if edge_idx in drumless and first_lodg_room:
                        d.door(f"turn_{edge_idx}_0", k)
                        first_lodg_room = False
                    edge_rooms[edge_idx].add(k)
                    last_l_room, last_l_u0 = r_e, cur_l
                    cur_l += w_use

                mw_l, pw_l = _cell_widths(d_edge[edge_idx])
                spans = partition_spans(cur_l, u1_l, min_w=mw_l, pref_w=pw_l,
                                        prev_u0=last_l_u0)
                first_span = 0
                if (spans and last_l_room is not None and last_l_u0 is not None
                        and abs(spans[0][0] - last_l_u0) < 1e-6):
                    # THE TAIL WAS FOLDED BACK: re-lay the room already there
                    # on the widened span instead of building a second one
                    ca, cb = spans[0]
                    f_x = st_l.room_fields(ca, -depth, cb, 0.0)
                    last_l_room["rect"] = tuple(f_x["rect"])
                    last_l_room.update({k_: v_ for k_, v_ in f_x.items() if k_ != "rect"})
                    first_span = 1
                for cell_i, (ca, cb) in enumerate(spans[first_span:], start=first_span):
                    f_cell = st_l.room_fields(ca, -depth, cb, 0.0)
                    req = chamber_queue.pop(0) if chamber_queue else None
                    key = f"cell_{edge_idx}_{cell_i}"
                    if req:
                        nm = _chamber_name(req, names, themes, th_i, seen_nms)
                        kind = _room_role(req["kind"])
                        beds = [tuple(b) for b in req.get("beds", [])]
                        owners = list(req.get("owners", []))
                        cradles = int(req.get("cradles", 0) or 0)
                        reserved = False
                    else:
                        th = themes[th_i[0] % len(themes)]
                        th_i[0] += 1
                        nm = f"The {th} Room"
                        kind = "lodging"
                        beds = [("Bed", 1)]
                        owners = []
                        cradles = 0
                        reserved = True

                    r_cell = d.room(key, nm, 0, tuple(f_cell["rect"]), kind, "court",
                                    beds=beds, owners=owners, reserved=reserved, cradles=cradles, privacy=2)
                    r_cell.update({k: v for k, v in f_cell.items() if k != "rect"})
                    d.door(key, "courtyard")
                    if edge_idx in drumless and first_lodg_room:
                        d.door(f"turn_{edge_idx}_0", key)
                        first_lodg_room = False
                    edge_rooms[edge_idx].add(key)

        # 6E. The Keep (variant keep_drum): the great tower, its lobby, its stair
        if keep_K is not None and keep is not None:
            # Which split of the drum: the ranges are laid now, so prefer one
            # whose ground chamber has a range room against its range-end cut
            # to door into (a range can end short of the keep, and then the
            # court door off the lobby is the keep's only way in).
            flank_z0 = [r for r in d.rooms
                        if r["z"] == 0 and (r["key"] in edge_rooms[keep_K]
                                            or r["key"] in edge_rooms[(keep_K - 1) % nc])]

            # the lobby holds both dock faces: door it into every flank room
            # it shares a straight wall with
            lobby_probe = {"poly": keep["lobby_poly"], "rect": keep["lobby_rect"], "z": 0}
            neighbours = [r_o["key"] for r_o in flank_z0 if _wall_span(lobby_probe, r_o) >= 0.9]

            keep_spec = {0: ("keep_armoury", "Keep Armoury", "armoury", 0, 0),
                         1: ("keep_chamber", "Keep Chamber", "state_chamber", 2, 2),
                         2: ("keep_lord", "The High Chamber", "family_chamber", 3, 2)}
            for z_k in ((0, 1, 2) if sp_curr == 3 else (0, 1)):
                k_key, k_name, k_kind, k_priv, k_fancy = keep_spec[z_k]
                r_keep = d.room(k_key, k_name, z_k, tuple(keep["room_rect"]), k_kind, "court",
                                privacy=k_priv, fancy=k_fancy)
                r_keep["poly"] = [list(p) for p in keep["room_poly"]]

                lob_key = f"keep_lobby_{z_k}"
                r_lob = d.room(lob_key, "Keep Lobby", z_k, tuple(keep["lobby_rect"]),
                               "mural_passage", "court")
                r_lob["poly"] = [list(p) for p in keep["lobby_poly"]]

                st_key = f"keep_stair_{z_k}"
                sx1, sy1, sx2, sy2 = keep["stair_rect"]
                r_st = d.room(st_key, "Keep Stair", z_k, tuple(keep["stair_rect"]), "stairs", "none")
                r_st["poly"] = [[sx1, sy1], [sx2, sy1], [sx2, sy2], [sx1, sy2]]

                d.door(k_key, lob_key)
                d.door(lob_key, st_key)     # the stair cell sits in the lobby
                if z_k > 0:
                    d.stairs.append([f"keep_stair_{z_k - 1}", st_key])

            # the bite is the chamber's own round wall on the yard: its door
            d.door("keep_armoury", "courtyard")
            # and the lobby opens into the ranges on the dock faces
            for nb in neighbours:
                d.door("keep_lobby_0", nb)

        # 7. THE UNDERCROFT (z = -1). The great hall stood over one vaulted
        # space running its WHOLE length -- that is what an undercroft is --
        # not two 4 m cellar rooms under one corner of the range with bare
        # ground under the rest of the hall. The wine cellar and a store take
        # its far end, and the cellar stair in the drum is unchanged.
        run_c = u1_h - u0_h
        # 2.9, not 2.8: the width law's floor is exclusive and the rect is
        # rounded to millimetres on the way through
        w_wine = min(3.6, max(2.9, round(run_c * 0.22, 2)))
        w_store = 3.0 if run_c >= 14.0 else 0.0
        if run_c - w_wine - w_store < 4.0:
            w_store = 0.0
            w_wine = max(2.9, min(w_wine, run_c - 4.0))
        und_end = round(u1_h - w_wine - w_store, 3)

        f_und = st_hall.room_fields(u0_h, -dh_act, und_end, 0.0)
        r_und = d.room("undercroft", "Undercroft", -1, tuple(f_und["rect"]), "undercroft", "none")
        r_und.update({k: v for k, v in f_und.items() if k != "rect"})
        d.door(f"drum{h_edge}_sub", "undercroft")
        edge_rooms[h_edge].add("undercroft")

        wine_end = u1_h if not w_store else round(und_end + w_wine, 3)
        f_wine = st_hall.room_fields(und_end, -dh_act, wine_end, 0.0)
        r_wine = d.room("wine_cellar", "Wine Cellar", -1, tuple(f_wine["rect"]),
                        "wine_cellar", "none")
        r_wine.update({k: v for k, v in f_wine.items() if k != "rect"})
        d.door("undercroft", "wine_cellar")
        edge_rooms[h_edge].add("wine_cellar")

        if w_store:
            f_sto = st_hall.room_fields(wine_end, -dh_act, u1_h, 0.0)
            r_sto = d.room("cellar_store", "The Cellar Store", -1, tuple(f_sto["rect"]),
                           "undercroft", "none")
            r_sto.update({k: v for k, v in f_sto.items() if k != "rect"})
            d.door("wine_cellar", "cellar_store")
            edge_rooms[h_edge].add("cellar_store")

        # 8. Upper Storeys (z = 1, and z = 2 if sp_curr == 3)
        antechamber_placed = False
        nursery_placed = False
        council_placed = False
        war_placed = False
        total_cradles = sum(int(r.get("cradles", 0) or 0) for r in manifest.get("requirements", []))

        # THE HALL RANGE IS LAID FIRST on every upper storey. Its state
        # sequence claims the great chamber out of the essentials, and a
        # range laid before it had already taken that room off the queue and
        # built it — two rooms on one key, the second of them a ghost with no
        # walls (tier 4 seed 5).
        range_order = [h_edge] + [x for x in range(nc) if x != h_edge]

        for z_lvl in (1, 2) if sp_curr == 3 else (1,):
            for i in range_order:
                st = strips[i]
                u0, u1 = c_cells[i], st.length - c_cells[(i + 1) % nc]
                next_d = (i + 1) % nc

                if v_curr == "bare_curtain" and i in lodg_edges:
                    if z_lvl == 1:
                        ww_key = f"wall_walk_{i}"
                        ww_name = f"{ORDINALS[i % len(ORDINALS)]} Wall Walk"
                        f_ww = st.room_fields(u0, -2.0, u1, 0.0)
                        r_ww = d.room(ww_key, ww_name, 1, tuple(f_ww["rect"]), "battlements", "none")
                        r_ww.update({k: v for k, v in f_ww.items() if k != "rect"})
                        d.door(f"drum{i}_1", ww_key)
                        d.door(ww_key, f"drum{next_d}_1")
                        edge_rooms[i].add(ww_key)
                    continue

                is_lg = (z_lvl == 1 and i == lg_e and v_curr != "bare_curtain")
                # THE ENFILADE. A gallery on every range gave every upper
                # storey a corridor and a ribbon of 4 m cells off it, which is
                # a barracks, not a castle. A real one had a gallery on one or
                # two sides -- the long gallery, and the court side of the
                # hall range -- and elsewhere rooms that opened INTO EACH
                # OTHER: state chamber to withdrawing chamber to bedchamber to
                # closet, and lodgings in pairs. So only the hall range and
                # the long-gallery range keep their walk; every other range
                # reclaims the gallery's depth, lays its chambers the FULL
                # depth of the range, and doors them one to the next, the two
                # ends opening on the drums (or the Turn, or the keep lobby)
                # so the storey is still walkable end to end.
                has_gal = (i == h_edge) or is_lg
                # the long gallery is 4 m deep where the range can spare it:
                # a 6.4 m range with a 4 m gallery leaves 2.4 m of study, and
                # the width law's floor for a study is 2.8
                gal_depth = (max(GALLERY_DEPTH, min(LONG_GALLERY_DEPTH, d_edge[i] - 3.4))
                             if is_lg else GALLERY_DEPTH)
                gal_key = None
                if has_gal:
                    gal_kind = "long_gallery" if is_lg else "mural_passage"
                    gal_name = ("Long Gallery" if is_lg
                                else f"{ORDINALS[i % len(ORDINALS)]} Gallery")
                    gal_key = "long_gallery" if is_lg else f"gal_{i}_{z_lvl}"
                    f_gal = st.room_fields(u0, -gal_depth, u1, 0.0)
                    r_gal = d.room(gal_key, gal_name, z_lvl, tuple(f_gal["rect"]), gal_kind, "court")
                    r_gal.update({k: v for k, v in f_gal.items() if k != "rect"})
                    d.door(_vertex_key(i, z_lvl), gal_key)
                    d.door(gal_key, _vertex_key(next_d, z_lvl))
                    edge_rooms[i].add(gal_key)
                else:
                    gal_depth = 0.0

                v_lo, v_hi = -d_edge[i], -gal_depth
                room_d = d_edge[i] - gal_depth
                # THE STATE SUITE STANDS ON THE HALL. The user, on a tier-3
                # ring: *"the war room, council room and great hall are all
                # quite small compared to some other rooms"*. Where the hall
                # below projects, the storey over it is as deep as the hall
                # is, so the council and the war room read as a suite the
                # size of the hall and not as cells in the ribbon.
                # A bay standing INTO the court carries no storey: the court
                # keeps its sky, and the suite above sits on the range proper.
                if i == h_edge and z_lvl == 1 and hall_proj > 0.01 and not hall_in:
                    # ...and the suite is only as deep as its own RUN will
                    # let it be: the proportion law wants 55 % of the depth
                    # across, so a 27 m deep storey on an 11 m run cannot
                    # seat the lord's chamber and its garderobe, let alone
                    # the council (tier-5 seeds 6 and 18: "room solar is
                    # 9.3 x 27.6: too skinny").
                    cap_d = max(room_d, (u1 - u0 - 1.95) / ASPECT_MIN)
                    use_proj = max(0.0, min(hall_proj, cap_d - room_d))
                    v_lo -= use_proj
                    room_d += use_proj

                chain: list[str] = []
                tail: list = []      # [the last room laid, the u it starts at]

                def _hang(key: str, room: dict | None = None,
                          u_start: float | None = None) -> None:
                    """Hang a chamber's door: on the gallery where the range
                    has one, otherwise on the room laid before it -- and, for
                    the first of the run, on the tower at this end."""
                    if gal_key is not None:
                        d.door(key, gal_key)
                    elif chain:
                        d.door(chain[-1], key)
                    else:
                        d.door(_vertex_key(i, z_lvl), key)
                    chain.append(key)
                    if (room is not None and abs(float(room.get("yaw", 0.0) or 0.0)) > 1e-9
                            and abs(room["rect"][1] - (st.origin[1] + v_lo)) < 0.01):
                        # BF 12-02: a ROTATED range room skips classify_sides
                        # (geometry.py keeps d.room's "N"), but its local
                        # y1 (v_lo) is the curtain and y2 the gallery/court:
                        # "N" put the study's shelves and desk on the door
                        # wall. Its outer wall is "S" in its own frame.
                        room["outer"] = "S"
                    if room is not None and u_start is not None:
                        tail[:] = [room, u_start]

                def _fold(spans_: list) -> int:
                    """``partition_spans`` folds a too-short tail back into
                    the room laid before it. When it has, re-lay that room on
                    the widened first span and skip it here."""
                    if spans_ and tail and abs(spans_[0][0] - tail[1]) < 1e-6:
                        r_last = tail[0]
                        f_x = st.room_fields(spans_[0][0], v_lo, spans_[0][1], v_hi)
                        r_last["rect"] = tuple(f_x["rect"])
                        r_last.update({k_: v_ for k_, v_ in f_x.items() if k_ != "rect"})
                        return 1
                    return 0

                def _close_enfilade(cur_end: float | None = None) -> None:
                    """A RANGE IS BUILT END TO END on the upper storeys too.
                    Without a gallery there is nothing spanning the run, so a
                    tail too short to seat a cell of its own would be an
                    unbuilt gap AND would leave the far tower with no wall to
                    door on: the last room laid takes it."""
                    if tail and cur_end is not None and cur_end < u1 - 0.05:
                        r_last, ul = tail
                        f_x = st.room_fields(ul, v_lo, u1, v_hi)
                        r_last["rect"] = tuple(f_x["rect"])
                        r_last.update({k_: v_ for k_, v_ in f_x.items() if k_ != "rect"})
                    if gal_key is None and chain:
                        d.door(chain[-1], _vertex_key(next_d, z_lvl))

                if z_lvl == 1 and i == h_edge:
                    # THE STATE SEQUENCE over the great hall: the great
                    # chamber a guest is received in, the withdrawing chamber
                    # behind it, the lord's own bedchamber behind that and his
                    # closet off it -- each opening into the next, as well as
                    # onto the gallery the hall range keeps. The council hall
                    # takes what is left of the run beyond them.
                    lord_first = _first_name(names.get(lord_req["owners"][0], "")) if lord_req and lord_req.get("owners") else ""
                    solar_name = f"{lord_first}'s Solar" if lord_first else "Solar"
                    w_state = max(4.8, round(ASPECT_MIN * room_d + 0.15, 2))
                    w_grand = max(6.6, round(0.55 * room_d + 0.1, 1))
                    w_sol = w_grand if v_curr == "hall_block" else w_state
                    w_gard = 1.6
                    w_clo = 1.8 if tier >= 4 else 0.0
                    run_h = u1 - u0
                    # every state room is sized from the tier table against
                    # the depth this storey has, never under the proportion
                    # law's floor nor under 1.4 of the biggest bedchamber
                    def _w_state(kind_, floor_):
                        return round(max(floor_, state_run(kind_, tier, room_d,
                                                           LODGING_AREA)), 2)
                    w_withdraw = _w_state("withdrawing_chamber", w_state)
                    w_gchamber = _w_state("great_chamber",
                                          w_grand if v_curr == "hall_block" else w_state)
                    # THE SUITE SPLITS ACROSS THE HALL'S WIDTH, not along it.
                    # The council and the war room are ASPECT_EXEMPT, so over
                    # a hall standing nineteen metres deep ``state_run`` gave
                    # the war room its eighty square metres as a 4 x 20 strip
                    # (the user, on the tier-5 sheet: the council hall and the
                    # war room over the hall are narrow strips along the run).
                    # Every room of the suite spans the block's FULL DEPTH, so
                    # every one of them takes the proportion law's own width as
                    # its floor whatever its kind.
                    # never under what its board and a council's seats need
                    # (strips.role_min) across this block's depth
                    min_cncl_w = max(_w_state("council", w_state),
                                     role_run("council", room_d))
                    w_war_h = _w_state("war_room", w_state)

                    seq: list[tuple[str, str, str, float, dict]] = [
                        ("withdrawing", "The Withdrawing Chamber", "antechamber", w_withdraw,
                         {"fancy": 1}),
                        ("solar", solar_name, "family_chamber", w_sol,
                         {"beds": [tuple(b) for b in (lord_req["beds"] if lord_req else [("Canopy Bed", 1)])],
                          "owners": list(lord_req["owners"] if lord_req else []),
                          "privacy": 3, "fancy": 2}),
                        ("garderobe_solar", "Garderobe", "garderobe", w_gard, {}),
                    ]
                    if "great_chamber" not in d.by_key:
                        seq.insert(0, ("great_chamber", "The Great Chamber", "great_chamber",
                                       w_gchamber, {"fancy": 2}))
                    # the closet shares the garderobe's cell rather than
                    # following it: both must open off the BEDCHAMBER, and a
                    # closet laid past the garderobe touches only the
                    # garderobe. They split the cell across the range's depth.
                    if w_clo:
                        seq[-1] = ("garderobe_solar", "Garderobe", "garderobe",
                                   max(w_gard, w_clo), {"_pair": ("closet_solar",
                                                                  "The Lord's Closet", "closet")})

                    # a short range gives up the state rooms one at a time; the
                    # lord's own bedchamber and its garderobe are never dropped
                    def _tot(s_):
                        return sum(x[3] for x in s_)
                    for drop in ("great_chamber", "withdrawing"):
                        if _tot(seq) + min_cncl_w + w_war_h <= run_h:
                            break
                        seq = [x for x in seq if x[0] != drop]
                    if _tot(seq) + 3.4 > run_h:
                        seq = [x for x in seq if x[0] in ("solar", "garderobe_solar")]

                    rem = run_h - _tot(seq)
                    # THE COUNCIL AND THE WAR ROOM ARE ONE SUITE over the
                    # hall, not two cells in the ribbon: the war room comes
                    # off the council hall's own end, and where the run will
                    # not seat both at their tier's size they share what
                    # there is three parts to two rather than the war room
                    # going off to be a cell on the gate range.
                    wr = 0.0
                    if rem >= min_cncl_w + w_war_h:
                        wr = w_war_h
                    elif rem >= max(2.0 * w_state, role_run("council", room_d) + w_state):
                        # ... never sharing the council below its role
                        # minimum (a 5.9 m council seated 8 at its board)
                        wr = round(min(max(w_state, rem * 0.4),
                                       rem - role_run("council", room_d)), 2)
                    if wr:
                        seq.append(("council", "The Council Hall", "council",
                                    rem - wr, {"fancy": 2}))
                        seq.append(("war_room", "War Room", "war_room", wr, {}))
                        council_placed = True
                        war_placed = True
                    elif rem >= max(w_state, role_run("council", room_d)):
                        # the council alone takes the WHOLE remainder rather
                        # than sharing it with the war room and both coming
                        # out strips; the war room then stands on the gate
                        # range, where the storey is shallow and it reads
                        # square
                        seq.append(("council", "The Council Hall", "council", rem, {"fancy": 2}))
                        council_placed = True
                    else:
                        # no room for the council over the hall AT ITS OWN
                        # WIDTH: it joins the essentials — sized from the
                        # tier table against a shallow range, where 60 m^2
                        # reads better than 70 in a four-metre strip — and
                        # the lord's chamber takes the slack -- or, where
                        # there is a room's worth, the war room does (the
                        # solar stretched by a council-sized slack failed the
                        # proportion law: 5.2 x 12.7, and the ring was lost)
                        if rem >= w_state:
                            seq.append(("war_room", "War Room", "war_room", rem, {}))
                            war_placed = True
                        else:
                            seq = [(k_, n_, kd_, (w_ + rem if k_ == "solar" else w_), e_)
                                   for k_, n_, kd_, w_, e_ in seq]
                        # (queued at its tier's width over the short-side
                        # floor: _law_w adds the run its board needs across
                        # whichever range takes it; a long-side floor here
                        # inflated _sw's cap to a 12.8 m hall)
                        essential_queue.insert(0, ("council", "The Council Hall", "council",
                                                   _sw("council", max(4.5, role_min("council")[0])),
                                                   {"fancy": 2}))
                    if any(x[0] == "great_chamber" for x in seq):
                        essential_queue = [it for it in essential_queue if it[0] != "great_chamber"]

                    cur = u0
                    prev_state = None
                    for si, (k_s, nm_s, kind_s, w_s, extra_s) in enumerate(seq):
                        u_end = u1 if si == len(seq) - 1 else cur + w_s
                        pair = extra_s.pop("_pair", None) if extra_s else None
                        v_mid = (v_lo + v_hi) / 2.0 if pair else v_lo
                        f_s = st.room_fields(cur, v_mid, u_end, v_hi)
                        r_s = d.room(k_s, nm_s, 1, tuple(f_s["rect"]), kind_s, "outer", **extra_s)
                        r_s.update({k_: v_ for k_, v_ in f_s.items() if k_ != "rect"})
                        if k_s in ("garderobe_solar", "closet_solar"):
                            d.door("solar", k_s)          # a dead end off the bedchamber
                        else:
                            _hang(k_s, r_s, cur)
                            if prev_state is not None and k_s not in ("council", "war_room"):
                                d.door(prev_state, k_s)   # the enfilade itself
                            if k_s == "war_room" and "council" in d.by_key:
                                d.door("council", "war_room")
                            prev_state = k_s
                        edge_rooms[h_edge].add(k_s)
                        if pair:
                            p_key, p_name, p_kind = pair
                            f_p = st.room_fields(cur, v_lo, u_end, v_mid)
                            r_p = d.room(p_key, p_name, 1, tuple(f_p["rect"]), p_kind, "outer",
                                         privacy=3)
                            r_p.update({k_: v_ for k_, v_ in f_p.items() if k_ != "rect"})
                            d.door("solar", p_key)
                            edge_rooms[h_edge].add(p_key)
                        cur = u_end
                    _close_enfilade(u1)
                    if hall_bank:
                        _lay_bank(z_lvl)
                    continue

                if z_lvl == 1 and i == 0:
                    cur = u0
                    if not war_placed:
                        w_war = round(max(4.0, state_run("war_room", tier, room_d,
                                                         LODGING_AREA)), 2)
                        w_war = min(w_war, max(4.0, (u1 - u0) * 0.5))
                        f_war = st.room_fields(cur, v_lo, cur + w_war, v_hi)
                        r_war = d.room("war_room", "War Room", 1, tuple(f_war["rect"]), "war_room", "outer")
                        r_war.update({k: v for k, v in f_war.items() if k != "rect"})
                        _hang("war_room", r_war, cur)
                        edge_rooms[0].add("war_room")
                        war_placed = True
                        cur += w_war

                    mw_g, pw_g = _cell_widths(
                        room_d, 3.5, 4.0 if v_curr == "bare_curtain" else 4.6)
                    # THE COUNCIL TAKES THE GATE RANGE beside its war room.
                    # Evicted from the hall range, it used to wait in the
                    # essentials while this range -- the longest, the gate
                    # stands on it -- was cut into bedrooms, and land on a
                    # later range at a width SHORTER than the range is deep,
                    # so its board turned across the room, the side seats
                    # backed into the end walls' doors and were pulled in
                    # (the player, 10-29: "the council hall is crammed into
                    # this tiny room"). Laid here, longer than the range is
                    # deep, the board runs along the range with its seats
                    # facing solid walls, and the suite is whole again: war
                    # room, council, then the chambers. If it costs the roster
                    # a room, the caller rebuilds without it (council_gate).
                    cncl_gate = False
                    if (council_gate and not council_placed and essential_queue
                            and essential_queue[0][0] == "council"):
                        w_cncl = max(essential_queue[0][3], round(room_d + 0.5, 2),
                                     CHAMBER_PREF_W.get("council", 9.0))
                        if (u1 - cur) >= w_cncl - 1e-6:
                            k_c, nm_c, kind_c, _w_c, extra_c = essential_queue.pop(0)
                            # a tail too short for a chamber of its own is the
                            # council's: folded back by partition_spans it
                            # would halve the hall with it instead
                            c_end = u1 if (u1 - cur - w_cncl) < mw_g else cur + w_cncl
                            f_c = st.room_fields(cur, v_lo, c_end, v_hi)
                            r_c = d.room(k_c, nm_c, 1, tuple(f_c["rect"]), kind_c, "outer",
                                         **extra_c)
                            r_c.update({k_: v_ for k_, v_ in f_c.items() if k_ != "rect"})
                            _hang(k_c, r_c, cur)
                            edge_rooms[0].add(k_c)
                            council_placed = True
                            council_gate_state["moved"] = True
                            cncl_gate = True
                            cur = c_end
                    spans = partition_spans(cur, u1, min_w=mw_g, pref_w=pw_g,
                                            prev_u0=(tail[1] if tail and not cncl_gate else None))
                    fs = _fold(spans)
                    for ci, (ca, cb) in enumerate(spans[fs:], start=fs):
                        f_ch = st.room_fields(ca, v_lo, cb, v_hi)
                        req = chamber_queue.pop(0) if chamber_queue else None
                        key = f"gate_ch_{ci}"
                        if req:
                            nm = _chamber_name(req, names, themes, th_i, seen_nms)
                            kind = _room_role(req["kind"])
                            beds = [tuple(b) for b in req.get("beds", [])]
                            owners = list(req.get("owners", []))
                            cradles = int(req.get("cradles", 0) or 0)
                            reserved = False
                        else:
                            th = themes[th_i[0] % len(themes)]
                            th_i[0] += 1
                            nm = f"The {th} Room"
                            kind = "guest_chamber"
                            beds = [("Bed", 1)]
                            owners = []
                            cradles = 0
                            reserved = True

                        r_ch = d.room(key, nm, 1, tuple(f_ch["rect"]), kind, "outer",
                                      beds=beds, owners=owners, reserved=reserved, cradles=cradles, privacy=2)
                        r_ch.update({k: v for k, v in f_ch.items() if k != "rect"})
                        _hang(key, r_ch, ca)
                        edge_rooms[0].add(key)
                    _close_enfilade(spans[-1][1] if spans else cur)
                    continue

                if is_lg:
                    mw_st, pw_st = _cell_widths(room_d, 3.2, 4.0)
                    spans = partition_spans(u0, u1, min_w=mw_st, pref_w=pw_st)
                    for ci, (ca, cb) in enumerate(spans):
                        f_c = st.room_fields(ca, v_lo, cb, v_hi)
                        if tier >= 4 and not antechamber_placed:
                            k, nm, kind = "antechamber", "The Antechamber", "antechamber"
                            antechamber_placed = True
                        else:
                            th = themes[th_i[0] % len(themes)]
                            th_i[0] += 1
                            k = f"study_{ci}"
                            nm = f"The {th} Study"
                            kind = "study"

                        r_c = d.room(k, nm, z_lvl, tuple(f_c["rect"]), kind, "outer",
                                     beds=[], owners=[], privacy=2)
                        r_c.update({k_: v_ for k_, v_ in f_c.items() if k_ != "rect"})
                        _hang(k, r_c, ca)
                        edge_rooms[i].add(k)
                    _close_enfilade(spans[-1][1] if spans else u0)
                    continue

                cur = u0
                if total_cradles > 0 and not nursery_placed and (u1 - cur) >= 4.2:
                    w_nur = 4.2
                    f_nur = st.room_fields(cur, v_lo, cur + w_nur, v_hi)
                    r_nur = d.room("nursery", "Nursery", z_lvl, tuple(f_nur["rect"]), "nursery", "outer",
                                   beds=[("Trundle Bed", 1)], cradles=total_cradles)
                    r_nur.update({k: v for k, v in f_nur.items() if k != "rect"})
                    _hang("nursery", r_nur, cur)
                    edge_rooms[i].add("nursery")
                    nursery_placed = True
                    cur += w_nur

                while essential_queue:
                    k, nm, kind, w_req, extra = essential_queue[0]
                    w_use = _law_w(kind, w_req, room_d)
                    if (u1 - cur) < w_use:
                        break
                    essential_queue.pop(0)

                    f_e = st.room_fields(cur, v_lo, cur + w_use, v_hi)
                    r_e = d.room(k, nm, z_lvl, tuple(f_e["rect"]), kind, "outer", **extra)
                    r_e.update({k_: v_ for k_, v_ in f_e.items() if k_ != "rect"})
                    _hang(k, r_e, cur)
                    edge_rooms[i].add(k)
                    cur += w_use

                if i == h_edge and v_curr == "hall_block":
                    min_ch_w = max(6.6, round(0.55 * room_d + 0.1, 1))
                    pref_ch_w = max(min_ch_w, 7.5)
                else:
                    # a chamber the whole depth of the range wants the width
                    # the proportion law asks for, not the 4 m a cell off a
                    # gallery used to be
                    min_ch_w, pref_ch_w = _cell_widths(
                        room_d, 3.5, max(CHAMBER_PREF_W.get("lodging_chamber", 4.6),
                                         4.0 if v_curr == "bare_curtain" else 4.6))
                # a tail too short for a chamber never folds back into the
                # council: past the stretch cap partition_spans would HALVE
                # it with a chamber (a 12.3 m hall cut to 7.0, seating 8);
                # _close_enfilade gives the council the tail instead
                spans = partition_spans(cur, u1, min_w=min_ch_w, pref_w=pref_ch_w,
                                        prev_u0=(tail[1] if tail and tail[0].get("kind")
                                                 != "council" else None))
                fs = _fold(spans)
                for ci, (ca, cb) in enumerate(spans[fs:], start=fs):
                    f_ch = st.room_fields(ca, v_lo, cb, v_hi)
                    req = chamber_queue.pop(0) if chamber_queue else None
                    key = f"ch_{i}_{z_lvl}_{ci}"
                    if req:
                        nm = _chamber_name(req, names, themes, th_i, seen_nms)
                        kind = _room_role(req["kind"])
                        beds = [tuple(b) for b in req.get("beds", [])]
                        owners = list(req.get("owners", []))
                        cradles = int(req.get("cradles", 0) or 0)
                        reserved = False
                    else:
                        th = themes[th_i[0] % len(themes)]
                        th_i[0] += 1
                        nm = f"The {th} Room"
                        kind = "guest_chamber"
                        beds = [("Bed", 1)]
                        owners = []
                        cradles = 0
                        reserved = True

                    r_ch = d.room(key, nm, z_lvl, tuple(f_ch["rect"]), kind, "outer",
                                  beds=beds, owners=owners, reserved=reserved, cradles=cradles, privacy=2)
                    r_ch.update({k: v for k, v in f_ch.items() if k != "rect"})
                    _hang(key, r_ch, ca)
                    edge_rooms[i].add(key)
                _close_enfilade(spans[-1][1] if spans else cur)

        # 8B. THE DRUMS ARE CHAMBERS. Every corner drum that could be split
        # (section 4) now gets the room behind its stair cell, on every
        # storey. They are dealt LAST so the ranges keep the roster order
        # they always had and the towers mop up whoever is left over. Each
        # chamber doors to its own stair and to every room of the two ranges
        # it docks that it shares 0.9 m of straight wall with.
        armoury_dealt = any(r["kind"] == "armoury" for r in d.rooms)
        stair_to_room: dict[str, str] = {}
        for i in sorted(drum_split):
            sp = drum_split[i]
            flank_keys = edge_rooms[i] | edge_rooms[(i - 1) % nc]
            for z_d in ((0, 1, 2) if sp_curr == 3 else (0, 1)):
                key = f"drum{i}_room_{z_d}"
                beds: list = []
                owners: list = []
                cradles = 0
                reserved = False
                if z_d == 0 and not armoury_dealt:
                    # the gate range holds the ONE guard room and gaol; a
                    # ground-floor tower is a store, and the catalog's
                    # nearest kind is the armoury
                    kind = "armoury"
                    nm = f"{ORDINALS[i % len(ORDINALS)]} Tower Armoury"
                    armoury_dealt = True
                else:
                    req = chamber_queue.pop(0) if chamber_queue else None
                    if req:
                        nm = _chamber_name(req, names, themes, th_i, seen_nms)
                        kind = _room_role(req["kind"])
                        beds = [tuple(b) for b in req.get("beds", [])]
                        owners = list(req.get("owners", []))
                        cradles = int(req.get("cradles", 0) or 0)
                    else:
                        th = themes[th_i[0] % len(themes)]
                        th_i[0] += 1
                        nm = f"The {th} Room"
                        kind = "lodging" if z_d == 0 else "guest_chamber"
                        beds = [("Bed", 1)]
                        reserved = True

                r_dr = d.room(key, nm, z_d, tuple(sp["room_rect"]), kind, "outer",
                              beds=beds, owners=owners, reserved=reserved,
                              cradles=cradles, privacy=2)
                r_dr["poly"] = [list(p) for p in sp["room_poly"]]
                d.door(key, f"drum{i}_{z_d}")
                for other in d.rooms:
                    if other is r_dr or other["z"] != z_d or other["key"] not in flank_keys:
                        continue
                    # not into a council (a second grand door on its end
                    # wall, its keep-out shortening the board) nor into the
                    # lord's garderobe or closet (dead ends off the
                    # bedchamber, never a way through). The drum room keeps
                    # its stair door, and the re-hang below moves a stair
                    # door that cannot reach such a room onto this chamber.
                    if other["kind"] in ("council", "garderobe", "closet"):
                        continue
                    if _wall_span(r_dr, other) >= DOOR_SPAN_SAFE:
                        d.door(key, other["key"])
                # NOT in edge_rooms: that set feeds the range massing bbox,
                # which is in the strip's LOCAL frame, and a drum room's rect
                # is in the plan frame. The drum has its own tower block.
                stair_to_room[f"drum{i}_{z_d}"] = key

        # A door hung on the whole drum can land on the half the split gave
        # the CHAMBER: the buttery sits in the outer half of the service
        # range's depth, so it docks the bulge, not the court-side cell.
        # Re-hang such a door on the chamber, which doors to the cell anyway.
        if stair_to_room:
            for dd in list(d.doors):
                ra, rb = d.by_key.get(dd["a"]), d.by_key.get(dd["b"])
                if ra is None or rb is None or ra["z"] != rb["z"]:
                    continue
                if _wall_span(ra, rb) >= DOOR_SPAN_DOUBTFUL:
                    continue
                for side, other in (("a", "b"), ("b", "a")):
                    alt = stair_to_room.get(dd[side])
                    if alt is None or alt == dd[other]:
                        continue
                    if _wall_span(d.by_key[alt], d.by_key[dd[other]]) >= DOOR_SPAN_SAFE:
                        if any(x is not dd and {x["a"], x["b"]} == {alt, dd[other]}
                               for x in d.doors):
                            d.doors.remove(dd)
                        else:
                            dd[side] = alt
                        break

        # 9. Pallets and Spill
        for p in manifest.get("pallets", []):
            role_key = p.get("room_role")
            target = role_key if role_key in d.by_key else None
            if target is None:
                if role_key in ("kitchen", "buttery", "pantry", "larder", "scullery"):
                    target = "kitchen"
                else:
                    target = "servant_dorm" if "servant_dorm" in d.by_key else "great_hall"
            room = d.by_key.get(target) or d.by_key["great_hall"]
            room["beds"].append(["Straw Pallet", int(p.get("count", 1))])
            room["owner_cids"].extend(p.get("owners", []))

        # LAST CHANCE FOR AN ESSENTIAL. A tier-5 ring deals a dozen essential
        # rooms before its chambers, and on a short ring the last two of them
        # -- the bakehouse and the brewhouse -- were never reached: five
        # seeds in thirty failed attempt 0 on a missing role. Any FILLER room
        # still standing empty becomes one. Its key, its doors, its windows
        # and its place in the range all stand; only its name and its role
        # change, and its geometry already cleared the width and proportion
        # laws as a chamber, which are no laxer for a bakehouse.
        if essential_queue:
            spare = [r for r in d.rooms
                     if r.get("reserved") and not r.get("owner_cids")
                     and r["kind"] in ("guest_chamber", "lodging")]
            spare.sort(key=lambda r: (r["z"] != 0, r["z"], r["key"]))
            while essential_queue and spare:
                k_e, nm_e, kind_e, _w_e, extra_e = essential_queue.pop(0)
                r_e = spare.pop(0)
                r_e["name"], r_e["kind"] = nm_e, kind_e
                r_e["reserved"], r_e["cradles"] = False, 0
                r_e["beds"] = [[a_, int(n_)] for a_, n_ in extra_e.get("beds", ()) if n_ > 0]
                r_e["owner_cids"] = list(extra_e.get("owners", ()))
                r_e["privacy"] = int(extra_e.get("privacy", 0) or 0)
                r_e["fancy"] = int(extra_e.get("fancy", 0) or 0)

        have_owners = set()
        for r in d.rooms:
            have_owners.update(r.get("owner_cids", []))
        want_owners = set()
        for req in manifest.get("requirements", []):
            if req.get("kind") != "guest_chamber":
                want_owners.update(req.get("owners", []))
        for p in manifest.get("pallets", []):
            want_owners.update(p.get("owners", []))

        # THE BITE: the great tower's (or a biting corner drum's) round wall
        # runs a few metres along
        # the court line past each dock, so the first cell of each flanking
        # range has no court wall left to door through (assemble rejects a
        # door with no shared span). Re-hang such a door on the room next
        # along the range, or on the keep lobby, whichever shares a wall.
        if keep_K is not None or bite_at:
            court_room = d.by_key["courtyard"]
            keep_doors = []
            for dd in list(d.doors):
                if dd["b"] != "courtyard" and dd["a"] != "courtyard":
                    continue
                other_key = dd["a"] if dd["b"] == "courtyard" else dd["b"]
                other = d.by_key.get(other_key)
                if other is None or other["z"] != 0 or _wall_span(other, court_room) >= 0.9:
                    continue
                d.doors.remove(dd)
                for cand in d.rooms:
                    if cand is other or cand["z"] != 0 or cand["key"] == "courtyard":
                        continue
                    if _wall_span(other, cand) >= 0.9:
                        keep_doors.append((other_key, cand["key"]))
                        break
            for a_k, b_k in keep_doors:
                if not any({dd["a"], dd["b"]} == {a_k, b_k} for dd in d.doors):
                    d.door(a_k, b_k)

        spilled = list(want_owners - have_owners)
        if council_gate_state["moved"] and (
                spilled or any(it[2] not in BAILEY_ESSENTIALS for it in essential_queue)):
            # the council on the gate range cost the roster a room: the caller
            # lays this ring again the old way
            council_gate_state["trouble"] = True
            return None
        # a bakehouse or the like sent out to the bailey is no failure, but
        # the caller weighs it against the old way's count
        council_gate_state["to_bailey"] = len(essential_queue)
        if v_curr == "bare_curtain" and (spilled or essential_queue):
            # Variant bare_curtain cannot house the roster; fall back to "none"
            return None

        # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
        from db.castle_plan import house_spilled_nobles
        spilled = house_spilled_nobles(d, spilled, manifest)
        if spilled:
            target = d.by_key.get("servant_dorm") or d.by_key["great_hall"]
            target["beds"].append(["Cot" if target["kind"] == "servant_dorm" else "Straw Pallet", len(spilled)])
            target["owner_cids"].extend(spilled)

        # 10. Massing
        top = max(r["z"] for r in d.rooms)
        storeys = top + 1
        range_h = 4.4 + 3.4 * storeys
        massing: list[dict] = []

        def box(kind, rect, h, roof, shape=None):
            m = {
                "kind": kind,
                "x1": round(rect[0], 3),
                "y1": round(rect[1], 3),
                "x2": round(rect[2], 3),
                "y2": round(rect[3], 3),
                "h": h,
                "roof": roof,
            }
            if shape:
                m["shape"] = shape
            massing.append(m)

        for i in range(nc):
            if v_curr == "bare_curtain" and i in lodg_edges:
                ww = d.by_key.get(f"wall_walk_{i}")
                if ww:
                    xs = [ww["rect"][0], ww["rect"][2]]
                    ys = [ww["rect"][1], ww["rect"][3]]
                    bb = [min(xs), min(ys), max(xs), max(ys)]
                    box("wall", bb, 4.4 + 3.4 * 1, "merlons")
                continue
            r_rooms = [r for r in d.rooms if r["key"] in edge_rooms[i]]
            if r_rooms:
                xs = [r["rect"][0] for r in r_rooms] + [r["rect"][2] for r in r_rooms]
                ys = [r["rect"][1] for r in r_rooms] + [r["rect"][3] for r in r_rooms]
                bb = [min(xs), min(ys), max(xs), max(ys)]
                h_extra = 2.0 if (i == h_edge and v_curr == "hall_block") else 0.0
                box("range", bb, range_h + h_extra, "gable")

        gp_rect = d.by_key["gate_passage"]["rect"]
        box("gate", [gp_rect[0] - 0.2, gp_rect[1] - 0.2, gp_rect[2] + 0.2, gp_rect[3] + 0.2], range_h + 1.8, "merlons")
        for tb in gate_towers:
            # the twin gatehouse drums stand a storey over the wall
            box("tower", tb, range_h + 2.5, "merlons",
                "cyl" if style.get("tower_shape") != "square" else None)

        for i in range(nc):
            if drum_shapes[i] is None:
                continue
            _poly, _rect, bb = drum_shapes[i]
            if i in drumless:
                box("range", bb, range_h, "gable")
            elif tower_kinds[i] == "square":
                box("tower", bb, range_h + 2.5, "merlons")
            else:
                # the client knows cylinders and boxes; an octagon reads as a
                # drum from the ground
                box("tower", bb, range_h + 2.5, "merlons", "cyl")

        if keep is not None:
            # the great tower stands a whole storey above the corner drums
            box("tower", keep["bbox"], range_h + 2.5 + 3.4, "merlons", "cyl")

        waives = ["battlements"]
        # A BAKEHOUSE IS AN OUTBUILDING. Whatever service room the ring could
        # not seat after the last chance above stands in the bailey with the
        # stables and the barn, not in the range: at tier 5 the dozen
        # essentials outran a short ring on four seeds in thirty and the
        # plan failed outright over a brewhouse. Only the service yard's own
        # trades may be waived this way; a chapel or a solar may not.
        for _it in essential_queue:
            if _it[2] in BAILEY_ESSENTIALS:
                waives.append(_it[2])
        if nursery_placed:
            for _rm in d.rooms:
                if _rm.get("key") != "nursery":
                    _rm["cradles"] = 0
        if total_cradles == 0:
            waives.append("nursery")
        if v_curr == "bare_curtain":
            waives.append("long_gallery")

        return {
            "version": PLAN_VERSION,
            "fort_id": fort_id,
            "seed": seed,
            "tier": tier,
            "archetype": "enclosure",
            "variant": v_curr,
            "variant_rolled": variant_rolled,
            "storeys": storeys,
            "rooms": d.rooms,
            "doors": d.doors,
            "stairs": d.stairs,
            "entrance": entrance,
            "courts": [clipped_poly],
            "grounds_size": GROUNDS_SIZE_BY_TIER.get(tier, 90.0),
            "style": style,
            "massing": massing,
            "_waives": waives,
            "_mirror": mirror,
        }

    def _build(v_b, n_b, sp_b, court_b):
        p_b = _build_layout(v_b, n_b, sp_b, court_b)
        if not council_gate_state["moved"]:
            return p_b
        if p_b is None or council_gate_state["trouble"]:
            return _build_layout(v_b, n_b, sp_b, court_b, council_gate=False)
        if council_gate_state["to_bailey"]:
            n_new = council_gate_state["to_bailey"]
            p_old = _build_layout(v_b, n_b, sp_b, court_b, council_gate=False)
            if p_old is not None and council_gate_state["to_bailey"] < n_new:
                return p_old
        return p_b

    plan = _build(variant, n_sides, s_pref, court)
    if plan is None:
        _fallback_none()
        plan = _build("none", 5, orig_s_pref, court)
    return plan
