"""Strips: where a part is laid.

A strip is a run of ground along an axis with a depth across it. Parts carve
rooms along a strip by cursor-walking from ``run0`` to ``run1``; the strip
frame is ``(u, v)`` where ``u`` runs along the axis and ``v`` across it, and
``to_rect`` turns a ``(u0, v0, u1, v1)`` box into a plan-frame rect. The
strip's extent along its axis is ``[run0, run1]`` EXCLUSIVE of the towers at
its ends: the corner belongs to the tower (castle_plan's quadrangle law,
``run0, run1 = -h + tower, h - tower``), and because both sides evaluate the
same expression the abutment is float-exact. ``validate_plan`` fails a
0.05 m^2 overlap, a 22 cm square, so nothing here may be "roughly" adjacent.

A part that cannot seat its ESSENTIAL rooms at ``CHAMBER_MIN_W`` returns
``None``; the skeleton grows the strip (``min_length``) and the attempt is
retried. Today's solvers truncated silently instead (range_z1, south_cells,
slice_strip), which is how guest rooms fell off the end of a ring.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

GALLERY_DEPTH = 2.2   # range_z1's gallery, castle_plan.py:888
# The grammar's own floor on a chamber's width. room_catalog.CHAMBER_MIN_W (2.6)
# is the legacy solvers' sliver limit and it produced rooms no visitor of a
# real castle recognises (user, 2026-09-20: "some rooms are really narrow");
# a medieval lodging cell is about 4 x 6 m. Only passages, stairs, closets and
# garderobes may be narrower than this.
GRAMMAR_MIN_W = 3.4
LODGING_CELL = (4.0, 6.0)   # the standard lodging: one room, its own door, a garderobe
# A gaol CELL (cells.py) is a lock-up, not a chamber: about 2-2.5 x 2.4-3 m.
NARROW_EXEMPT = frozenset({"mural_passage", "stairs", "closet", "garderobe", "gate_passage",
                           "long_gallery", "battlements", "wardrobe", "vestry", "oratory",
                           "bay", "cell", "loft"})
# Small rooms that ARE narrow in real castles (a gaol, a larder, a porter's
# lodge, a counting house): their floor is lower.
SMALL_MIN_W = 2.8
SMALL_KINDS = frozenset({"gaol", "well_chamber", "larder", "buttery", "pantry", "dairy", "still_room",
                         "counting", "steward_room", "treasury", "muniment_room", "antechamber",
                         "porter_lodge", "servery", "smithy", "bathhouse", "armoury", "wine_cellar",
                         "study", "undercroft", "mews", "guard_room", "servants_hall", "laundry",
                         "bakehouse", "brewhouse"})
# THE PROPORTION LAW (assemble.audit). A chamber on a deep strip that is
# 3.5 m wide and 9 m deep passes the width law and still reads as a corridor.
# A living room's short side is at least ASPECT_MIN of its long side; halls,
# galleries, passages, stairs, dorms and the small service rooms are exempt.
# It lives here rather than in assemble because the archetypes have to SIZE
# their cells against it, not merely be judged by it.
ASPECT_MIN = 0.55
ASPECT_EXEMPT = NARROW_EXEMPT | SMALL_KINDS | {"great_hall", "servant_dorm", "barracks",
                                               "stables", "kennels", "smithy",   # long by nature
                                               "kitchen", "undercroft", "chapel", "council",
                                               "war_room", "courtyard", "kitchen_court",
                                               "inner_court", "pleasance", "battlements"}


# --- THE STATE ROOMS -------------------------------------------------------
# The user, 2026-09-21: *"make the great hall, council hall and things like
# that grander for higher tiers"*, and, on a tier-3 enclosure: *"the war room,
# council room and great hall are all quite small compared to some other
# rooms; the war room is smaller than some of the guest bedrooms"*.
#
# A hall of 150 m^2 was the floor at EVERY tier, so a king's hall was a
# knight's hall. These are the target areas by tier (1-5). An archetype sizes
# the room from the table against the depth it has; a range that cannot give
# the run lets the room take the FULL range depth and PROJECT (a block proud
# of the range, or a bay into the court) rather than staying a cell.
STATE_ROOM_AREA = {
    "great_hall":          (150.0, 170.0, 200.0, 250.0, 320.0),
    "council":             (40.0, 50.0, 65.0, 85.0, 110.0),
    "great_chamber":       (45.0, 55.0, 70.0, 90.0, 110.0),
    "chapel":              (35.0, 45.0, 60.0, 80.0, 110.0),
    "war_room":            (30.0, 36.0, 45.0, 60.0, 80.0),
    "state_chamber":       (30.0, 36.0, 45.0, 55.0, 70.0),
    "withdrawing_chamber": (30.0, 36.0, 45.0, 55.0, 70.0),
}
STATE_KINDS = frozenset(STATE_ROOM_AREA)
# THE FLOOR RULE. A state room is never smaller than a bedroom: it is at
# least this much of the largest lodging or guest chamber on the plan, and
# the hall is at least this many council halls.
STATE_OVER_LODGING = 1.4
HALL_OVER_COUNCIL = 2.0
LODGING_AREA = LODGING_CELL[0] * LODGING_CELL[1]    # the standard cell, 24 m^2


def state_area(kind: str, tier: int, lodging_area: float = 0.0) -> float:
    """The target area of one state room at one tier, never under
    ``STATE_OVER_LODGING`` times the plan's largest bedroom."""
    row = STATE_ROOM_AREA.get(kind)
    if row is None:
        return 0.0
    a = row[min(4, max(0, int(tier) - 1))]
    if kind == "great_hall":
        a = max(a, HALL_OVER_COUNCIL * state_area("council", tier, lodging_area))
    return max(a, STATE_OVER_LODGING * float(lodging_area or 0.0))


def state_run(kind: str, tier: int, depth: float, lodging_area: float = 0.0,
              min_w: float = GRAMMAR_MIN_W, cap: float = 1e9) -> float:
    """How much run along a strip of ``depth`` the room's area asks for."""
    want = state_area(kind, tier, lodging_area)
    if want <= 0.0 or depth <= 0.1:
        return min_w
    run = want / float(depth)
    if kind not in ASPECT_EXEMPT:
        # THE PROPORTION LAW still binds: a 110 m^2 great chamber in a 7.4 m
        # range is 14.9 x 7.4 and reads as a corridor. Past this the room
        # must get its area by standing deeper (``state_project``), not
        # longer.
        run = min(run, float(depth) / ASPECT_MIN - 0.05)
    return max(min_w, min(cap, run))


def state_project(kind: str, tier: int, depth: float, run: float,
                  lodging_area: float = 0.0, max_proj: float = 9.0) -> float:
    """How far the room must stand PROUD of its range when the run it was
    given cannot reach the target area at the range's own depth. 0.0 when it
    already does. Capped: a hall is a hall, not a second range."""
    want = state_area(kind, tier, lodging_area)
    if want <= 0.0 or run <= 0.1 or depth * run >= want - 1e-6:
        return 0.0
    return round(min(max_proj, want / run - depth), 3)


# --- THE ROLE MINIMUM (2026-10-18) -------------------------------------------
# The player: some castles' rooms "are too small for their furniture, so
# tables and chairs spawn in odd places" — a council hall must hold its board
# and its seats. ROOM_CATALOG's per-role sizes are a designer's wish list (a
# council 6 x 8) that no solver ever read and that a range's room band (its
# depth less the gallery, 4.2-5.8 m) mostly cannot give; forcing it would
# widen whole ranges and, through THE PROPORTION LAW, every bedroom in them.
# This is instead what each room's furniture GROUP physically needs, derived
# from the footprints castle_plan lays (room_catalog.FOOTPRINT) and the
# layout's own formulas, as (short side, long side) in metres:
#
# council  the whole council (council_session.SEAT_CAP) at one board and the
#          lord's chair at its head, clear of its doorways (see _role_mins).
#          long: the board end to end beside a grand doorway's clear zone.
#          short: the seats either side clear of a normal doorway's zone.
# great_hall short: a trestle with its end chairs (2 x (1.95 + chair)) and a
#          walk past each end. long: the dais off its wall, two ranks of
#          trestles and benches with walks between, and the screens door's
#          keep-out (a portal's 2.5 m).
# chamber  short: the bed along its wall and a walk at its foot; long: the
#          bed beside a normal door's keep-out on one wall (a door and the
#          bed may share a wall; the decor takes another).
# dorm     short: two rows of cots facing across a walk; long: five cots a
#          row, a 0.3 m gap between each.
# A room under its minimum is NOT an audit failure (assemble.audit failing
# sends a plan to the legacy tower fallback and kills archetype diversity):
# the solvers grow toward it where they can, test_castle_plan.py reports the
# rest, and castle_plan's furnishing fits a SMALLER SET to a room that is
# still short (the safety net).
ROLE_WALK = 0.6


def _role_mins() -> dict:
    from db.room_catalog import BASE_INNER, FOOTPRINT, WALL_CLEAR
    import math as _m

    def up(v):
        return _m.ceil(v * 10.0 - 1e-6) / 10.0

    from db.council_session import SEAT_CAP
    from . import doors as _doors

    chair_hw, chair_hd = FOOTPRINT["Chair"]
    walls = 2 * BASE_INNER
    # THE COUNCIL SEATS TEN (user, 2026-11-30: "some of those tables only
    # seat 8 due to the size of the room. I think we need a minimum of 10
    # seats"). The board for SEAT_CAP seats, half a side, at the closest pitch
    # castle_plan draws them up to (0.95 m), the lord's chair at its head:
    # its run is abutting Refectory Tables + the head gap + the throne.
    # Across it, a seat tucked under each edge reaches `reach` off its line.
    _tl = 2 * FOOTPRINT["Refectory Table"][0]
    _per_side = (SEAT_CAP + 1) // 2
    board_run = (_m.ceil(_per_side * 0.95 / _tl - 1e-6) * _tl + 0.13
                 + 2 * FOOTPRINT["Throne"][1])
    reach = FOOTPRINT["Refectory Table"][1] + 2 * chair_hd - 0.1
    # long: the board end to end beside a GRAND doorway's clear zone on an
    # end wall (a council of 40 m^2 gets a grand door, doors.GRAND_KINDS),
    # and a wall's clearance. short: the seats on both sides clear of a
    # normal doorway's zone on either long wall (a grand one on a long wall
    # is passed by sliding the board along the room).
    council_long = walls + board_run + _doors.CLEAR_R["grand"] + WALL_CLEAR
    council_short = walls + 2 * (reach + _doors.CLEAR_R["normal"])
    unit_w = 2 * (1.95 + chair_hd)                       # a trestle across its end chairs
    unit_d = 2 * (1.05 + FOOTPRINT["Bench"][1])          # ... across its benches
    hall_short = unit_w + 2 * ROLE_WALK + walls
    hall_long = (BASE_INNER + 2 * FOOTPRINT["Dais"][1] + ROLE_WALK + 2 * unit_d
                 + 2 * ROLE_WALK + 2.5 + BASE_INNER)
    door_w = 2 * (0.75 + 0.3)                            # a normal door's keep-out
    # THE ROUND BOARD (user 11-30: "Drum towers, let the council have a round
    # table"): in a drum the council sits round one board (castle_plan's
    # council furnishing). Each way the room spans the board, the throne on its
    # ring (a hand clear of the edge) on one side and its mirror on the other,
    # a walk behind each, and the walls. A drum's doors stand on its ring, off
    # its furnishing rect, so no door zone is added.
    round_side = (walls + 2 * (FOOTPRINT["Round Table"][0] + 0.13 + 2 * FOOTPRINT["Throne"][1])
                  + 2 * ROLE_WALK)
    out = {
        "council": (up(council_short), up(council_long)),
        "council_round": (up(round_side), up(round_side)),
        "great_hall": (up(hall_short), up(hall_long)),
        "servant_dorm": (up(2 * (WALL_CLEAR + 2 * FOOTPRINT["Cot"][1]) + ROLE_WALK),
                         up(5 * 2 * FOOTPRINT["Cot"][0] + 4 * 0.3 + walls)),
    }
    for kind, bed in (("family_chamber", "Canopy Bed"), ("officer_chamber", "Bed"),
                      ("lodging", "Bed"), ("guest_chamber", "Bed")):
        bw, bd = FOOTPRINT[bed]
        out[kind] = (max(GRAMMAR_MIN_W, up(WALL_CLEAR + 2 * bd + 0.9 + BASE_INNER)),
                     up(2 * bw + door_w + walls))
    return out


_ROLE_MIN = None
# A room at least this square seats its council round a board (castle_plan,
# ranks) when it is shaped (a drum, a tower's polygon) or too short for the
# long board's run (a square corner tower of a manor, 7.9 m a side); a long
# slice of a round keep, and a square room the long board fits, keep the long
# board.
ROUND_ASPECT = 0.75


def round_council(room: dict) -> bool:
    """The council in this space sits round a board (see ROUND_ASPECT)."""
    x1, y1, x2, y2 = room["rect"]
    s, l_ = sorted((x2 - x1, y2 - y1))
    return (s + 1e-6 >= ROUND_ASPECT * l_
            and (bool(room.get("poly")) or l_ + 1e-6 < role_min("council")[1]))


def role_run(kind: str, depth: float) -> float:
    """The run along a strip of ``depth`` a room of ``kind`` needs to meet
    its role minimum: its short side when the depth already gives the long
    one, else its long side (a strip shallower than even the short side
    gives the long side and leaves the rest to the furniture's fallback).
    0.0 for a role with no minimum."""
    m = role_min(kind)
    if m is None:
        return 0.0
    short, long_ = m
    return short if depth + 1e-6 >= long_ else long_


def role_min(kind: str):
    """(short side, long side) in metres the room's furniture group needs, or
    None for a role with no such group. See THE ROLE MINIMUM above."""
    global _ROLE_MIN
    if _ROLE_MIN is None:
        _ROLE_MIN = _role_mins()
    return _ROLE_MIN.get(kind)


@dataclass
class Strip:
    key: str
    origin: tuple[float, float]      # plan-frame point at (u=0, v=0)
    axis: tuple[float, float]        # unit vector along u: (1,0) east, (0,1) north, (-1,0), (0,-1)
    depth: float                     # extent across (v), always positive
    run: tuple[float, float]         # (run0, run1) along u, exclusive of towers
    court_side: int = 0              # +1: the court lies at +v; -1: at -v; 0: none
    z0: int = 0
    storeys: int = 1
    cls: str = "lodging"             # hall | kitchen | state | lodging | gate | sacred
    mirror: bool = False
    min_length: float = 0.0          # a part that returned None asks for this much

    @property
    def length(self) -> float:
        return self.run[1] - self.run[0]

    @property
    def across(self) -> tuple[float, float]:
        """Unit vector along v: the axis rotated +90 deg (so for an eastward
        strip, +v is north)."""
        ax, ay = self.axis
        return (-ay, ax)

    def to_rect(self, u0: float, v0: float, u1: float, v1: float) -> list[float]:
        """A strip-frame box to a plan-frame rect. ``v`` is measured from the
        strip's origin line: v in [0, depth] is the strip itself; a gallery on
        the court side sits at v in [depth-2.2, depth] when court_side=+1."""
        ax, ay = self.axis
        bx, by = self.across
        ox, oy = self.origin
        xs, ys = [], []
        for u, v in ((u0, v0), (u1, v0), (u0, v1), (u1, v1)):
            xs.append(ox + ax * u + bx * v)
            ys.append(oy + ay * u + by * v)
        return [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]

    @property
    def yaw_deg(self) -> float:
        import math
        return math.degrees(math.atan2(self.axis[1], self.axis[0]))

    def room_fields(self, u0: float, v0: float, u1: float, v1: float) -> dict:
        """The ``rect`` (+ ``yaw``/``pivot`` when the strip is not along +x)
        of a room laid at strip coords: the rect is in a LOCAL frame where the
        strip runs along +x from its origin, so furnishing works unrotated,
        and assemble/emit rotate it about the origin by the strip's yaw. For
        an axis-aligned strip (axis (1,0)) it is a plain rect."""
        ox, oy = self.origin
        rect = [round(ox + u0, 3), round(oy + v0, 3), round(ox + u1, 3), round(oy + v1, 3)]
        yaw = self.yaw_deg
        if abs(yaw) < 1e-9:
            return {"rect": rect}
        return {"rect": rect, "yaw": round(yaw, 4), "pivot": [round(ox, 3), round(oy, 3)]}

    def room_band(self) -> tuple[float, float]:
        """The v-band rooms occupy once the court-side gallery (if any) is
        taken off: (v_lo, v_hi)."""
        if self.court_side > 0:
            return (0.0, self.depth - GALLERY_DEPTH)
        if self.court_side < 0:
            return (GALLERY_DEPTH, self.depth)
        return (0.0, self.depth)

    def gallery_band(self) -> Optional[tuple[float, float]]:
        if self.court_side > 0:
            return (self.depth - GALLERY_DEPTH, self.depth)
        if self.court_side < 0:
            return (0.0, GALLERY_DEPTH)
        return None


@dataclass
class PartResult:
    rooms: list[dict] = field(default_factory=list)      # plan-frame room dicts (via _Draft.room)
    doors: list[tuple[str, str]] = field(default_factory=list)
    stair_hosts: list[str] = field(default_factory=list)  # keys of rooms that may carry a stair
    court_doors: list[str] = field(default_factory=list)  # keys that open onto the court


def slice_run(run: tuple[float, float], wants: list[float], min_w: float,
              absorb: float = 0.0) -> Optional[list[tuple[float, float]]]:
    """Cut ``[run0, run1]`` into consecutive spans of the wanted widths.

    Returns the spans, or None when the run cannot seat every want at
    ``min_w``. When the run is longer than the sum of wants the surplus is
    dealt evenly (so a range reads full, never a row of closets and a void);
    when shorter, every want shrinks proportionally down to ``min_w`` and no
    further. ``absorb``: a trailing sliver shorter than this joins the last
    span."""
    if not wants:
        return []
    total = run[1] - run[0]
    need_min = min_w * len(wants)
    if total + 1e-9 < need_min:
        return None
    want_sum = sum(wants)
    if want_sum <= total:
        extra = (total - want_sum) / len(wants)
        widths = [w + extra for w in wants]
    else:
        # shrink, but never below min_w: distribute the deficit over the rooms
        # that still have room to give
        widths = list(wants)
        deficit = want_sum - total
        for _ in range(64):
            give = [max(0.0, w - min_w) for w in widths]
            g = sum(give)
            if g <= 1e-9 or deficit <= 1e-9:
                break
            for i, w in enumerate(widths):
                cut = deficit * (give[i] / g)
                widths[i] = max(min_w, w - cut)
            deficit = sum(widths) - total
        if sum(widths) - total > 1e-6:
            return None
    spans = []
    u = run[0]
    for w in widths:
        spans.append((round(u, 3), round(u + w, 3)))
        u += w
    spans[-1] = (spans[-1][0], round(run[1], 3))  # float-exact end
    return spans


STRETCH_FACTOR = 1.6   # the most a span may be stretched to swallow a tail


def partition_spans(u_from: float, u_to: float, min_w: float = 3.6, pref_w: float = 4.8,
                    prev_u0: Optional[float] = None) -> list[tuple[float, float]]:
    """Cut a range's remaining run into cells of at least ``min_w``, aiming at
    ``pref_w``, AND BUILD IT END TO END.

    THE TAIL LAW. The old copy of this (arch_enclosure's) answered a run
    shorter than ``min_w`` with no spans at all, so whatever stretch of range
    was left after the essentials had been laid was simply never built -- the
    user, on seed 14 of the enclosure, 2026-09-21: "gaps in a range at z0".
    A range has no gaps: it is masonry from one tower to the next.

    So a run too short to seat a cell of its own is folded BACK into the room
    the caller laid last. Pass ``prev_u0``, the u where that room starts, and
    the spans are cut from there instead; the first span returned then covers
    that room's ground as well as the tail, and the caller re-lays it wider.
    The caller can see this has happened: ``spans[0][0] == prev_u0``.

    A stretched room must not become a corridor either, so the fold is capped
    at ``pref_w * STRETCH_FACTOR``; past the cap the room and the tail are cut
    into TWO even spans instead (both at least ``min_w`` by construction,
    since the pair is longer than 2 x min_w whenever the cap is exceeded).

    With no ``prev_u0`` to fold into, a too-short run still returns no spans:
    there is nothing in range for it to join."""
    avail = u_to - u_from
    if avail < min_w - 1e-5:
        if prev_u0 is None or u_to - prev_u0 < min_w - 1e-5:
            return []
        # fold the tail back into the room already laid
        total = u_to - prev_u0
        if total <= pref_w * STRETCH_FACTOR + 1e-9 or total < 2.0 * min_w - 1e-9:
            return [(round(prev_u0, 3), round(u_to, 3))]
        half = total / 2.0
        mid = prev_u0 + half
        return [(round(prev_u0, 3), round(mid, 3)), (round(mid, 3), round(u_to, 3))]
    n = max(1, int(avail // pref_w))
    if avail / (n + 1) >= min_w:
        n += 1
    while n > 1 and avail / n < min_w:
        n -= 1
    # a single cell that swallowed the whole run can read as a corridor; split
    # it when the halves still clear min_w
    while avail / n > pref_w * STRETCH_FACTOR and avail / (n + 1) >= min_w:
        n += 1
    span = avail / n
    return [(round(u_from + i * span, 3), round(u_from + (i + 1) * span, 3)) for i in range(n)]


# --- WEIGHTED SIZES ---------------------------------------------------------
# Every archetype's dimensions came off narrow uniform bands -- the enclosure's
# range depth was 7.2-7.6 m, four hundred millimetres of variety over a whole
# realm -- so two castles of the same archetype had the same silhouette to the
# eye. A wide band drawn UNIFORMLY is not the answer either: half the castles
# would then be freaks. What a realm looks like is a peak with tails: most
# ranges about 7.4 m deep, a few cramped, a few grand.
#
# The draw count is law, so nothing here draws. A roll the archetype already
# makes is re-mapped through a TABLE of (cumulative probability, value) knots.
# The map is monotone, so a seed at the short end of its old band is still at
# the short end of the spread; and a table is a piecewise-uniform density,
# each knot pair's probability mass over its width, so a narrow pair is a peak.


def weighted(t: float, knots) -> float:
    """``t`` in [0, 1] through a table of ``(cumulative_p, value)`` knots.

    The first knot's p must be 0.0 and the last's 1.0."""
    t = min(1.0, max(0.0, float(t)))
    for i in range(1, len(knots)):
        p0, v0 = knots[i - 1]
        p1, v1 = knots[i]
        if t <= p1 or i == len(knots) - 1:
            f = 0.0 if p1 <= p0 else (t - p0) / (p1 - p0)
            return v0 + (v1 - v0) * min(1.0, max(0.0, f))
    return float(knots[-1][1])


def spread(value: float, lo: float, hi: float, knots) -> float:
    """A draw already taken uniformly on ``[lo, hi]``, re-mapped through
    ``knots``. No new draw: the archetype keeps the roll it always made."""
    t = 0.5 if hi <= lo else (float(value) - lo) / (hi - lo)
    return weighted(t, knots)


def widen(value: float, lo: float, hi: float, grow_knots=None) -> float:
    """A uniform length band stretched to +/- 30 %, the long tail toward LONG.

    The band keeps its own ordering and is scaled by a factor running from
    0.70 at the short end to 1.30 at the long end -- but 55 % of seeds land at
    or under their old length and the growth past +12 % is the top fifth only,
    so a long wing is remarkable rather than routine."""
    t = 0.5 if hi <= lo else (float(value) - lo) / (hi - lo)
    f = weighted(t, grow_knots or LONG_TAIL)
    return (lo + t * (hi - lo)) * (1.0 + f)


# A range is 7.4 m deep in the main, 6.4 at its meanest, 9.0 for a grand one.
RANGE_DEPTH = ((0.00, 6.4), (0.12, 7.0), (0.38, 7.3), (0.70, 7.7), (0.86, 8.2), (1.00, 9.0))
# A corner drum's apothem: 3.2 m in the main, 2.6 at its smallest, 4.4 fat.
# The 5-6 m GREAT TOWER at one corner is not in here -- that is a separate crc
# gate in the archetype, at p 0.10.
TOWER_APOTHEM = ((0.00, 2.6), (0.14, 3.0), (0.44, 3.2), (0.72, 3.5), (0.88, 3.9), (1.00, 4.4))
# The +/- 30 % stretch, leaning short.
LONG_TAIL = ((0.00, -0.30), (0.20, -0.12), (0.55, 0.0), (0.80, 0.12), (1.00, 0.30))
