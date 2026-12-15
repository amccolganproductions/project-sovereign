"""Archetype G — the multi-ward castle (tiers 4-5, Windsor).

Three wards in line south to north, all in one footprint (assemble centres it;
the plan is 70-110 m long):

1. LOWER WARD (south):
   - Court room: key "courtyard", name "Courtyard", kind "courtyard", z 0, windows "none".
   - GATE RANGE on the south:
     * gate_passage (key "gate_passage", name "Gate Passage", ENTRANCE on plan's south edge)
     * porter_lodge (key "porter_lodge", name "Porter's Lodge")
     * guard_room (key "guard_room", name "Guard Room", garrison bunks)
     * gaol (key "gaol", name "Gaol", locked gate door dc 15 off guard room)
     * barracks (key "barracks" or "barracks_1"/"barracks_2", garrison bunks; two rooms if bunks > 8)
   - SIDE RANGES:
     * stables ("Stables"), smithy, armoury, royal mews ("Royal Mews"), laundry,
       bakehouse, brewhouse, lodging cells at z0
     * lodgings and guests at z1 off 2.2 m galleries
     * a CHAPEL BLOCK (the chapel, key "chapel", name "Chapel", >= 80 m^2, tall)
       on one side range at z0 with a vestry
   - Two stacked stair towers at the south corners (SW and SE).

2. MIDDLE WARD:
   - Court room: key "middle_ward", name "Middle Ward", kind "inner_court", z 0, windows "none".
   - KEEP BLOCK on its west or east side (rolled):
     * A compact 15-17.5 m square block, 4 storeys (z0-z3), with the king's private lodgings stacked:
       - z0 guard chamber + undercroft stair down to keep vault at z-1
       - z1 the SOLAR (key "solar", name f"{lord}'s Solar") + garderobe + wardrobe
       - z2 the great_chamber (kind "great_chamber", "Great Chamber") + a study
       - z3 a nursery when cradles > 0 else an oratory; top battlements ("Keep Battlements")
       - its own stacked stair tower (stair_keep)
     * massing: a `tower` block with shape "cyl" over the keep (round from outside, rect rooms inside).
   - The rest of Middle Ward's ranges:
     * officer chambers and lodgings at z0 and z1.
   - Cross-range between middle and upper wards:
     * Upper Gate passage at z0
     * COUNCIL HALL (key "council", "The Council Hall") and WAR ROOM ("War Room") at z1
     * Guest chambers over the cross-range at z1.

3. UPPER WARD (north):
   - Court room: key "upper_ward", name "Upper Ward", kind "inner_court", z 0, windows "none".
   - THE STATE QUADRANGLE:
     * HALL RANGE on the north with buttery, pantry, screens passage, GREAT HALL (key "great_hall",
       >= 200 m^2 at tier 4, >= 240 m^2 at tier 5), servery at low end
     * At z1 the STATE SUITE in enfilade along one side range:
       - guard_chamber (kind "antechamber", "Guard Chamber")
       - presence chamber (kind "state_chamber", "Presence Chamber")
       - audience chamber (kind "state_chamber", "Audience Chamber")
       - throne room (kind "state_chamber", "Throne Room")
       - with a 2.2 m gallery behind them
     * LONG GALLERY (kind "long_gallery", "Long Gallery", 4.5 m deep, <= 40 m) on the other
       side range at z1; library ("Library") and withdrawing_chamber ("Withdrawing Chamber")
       off the long gallery
     * Stair towers at the north corners (NW and NE).

4. KITCHEN COURT (kind "kitchen_court", "Service Court", 12-16 m):
   - Behind the hall's low end outside the upper ward ring:
     kitchen (key "kitchen", within 3 hops), larder, counting ("Counting House"),
     still_room, dairy, bakehouse, brewhouse, servants_hall
   - z1 over the kitchen ring: servant dormitories (one room per requirement in demand.dorms;
     ALWAYS at least one "Servants' Dormitory" kind "servant_dorm").

5. UNDERCROFT z -1:
   - Under the hall range with wine_cellar ("Wine Cellar") via stacked NW stair.

6. BATTLEMENTS:
   - "South Walk" over the gate range at z2 from SE stair tower when s_pref is 2;
   - Keep top battlements at z3;
   - Waived with reason on gate range when s_pref is 3.

ROLLS in a fixed order from rng:
  1. mirror: rng.random() < 0.5
  2. s_pref: rng.choice((2, 2, 3))
  3. keep_side: rng.choice(("W", "E"))
  4. ward sizes: w_court, l_lower, keep_size, l_upper, range depths
  5. which side takes the state suite vs the long gallery: rng.choice(("W", "E"))
  6. optional rooms: drawn by weights in sorted order
  7. style: tint, moat (p 0.6), tower_shape, quirks, faith (as arch_tower)
  8. drum_ap: rng.uniform(0.7, 0.9) x range depth when tower_shape is round (all drums alike)

CRC GATES (never a draw: the draw count is law):
  - the PIVOT (p 0.50): the whole block from the CROSS-RANGE north is turned
    rigidly, 4-35 degrees on a weighted spread either way, about the middle
    of the cross-range's own south face; the cross-range and every room in
    it keep their square corners, and the MIDDLE WARD'S COURT becomes the
    wedge that takes up the turn. Clamped by the 40 m court cap (a yard too
    big to turn whole is dealt as two or three entries instead), by the
    middle ward's own depth, and by whatever range of the middle ward the
    block would come down on — such a range is shortened to meet the turned
    face. A castle that means to turn is built a little narrower
    (PIVOT_W_CAP).

WAIVES:
  - nursery: waived when household has zero cradles (top keep chamber used as private oratory);
  - battlements: gate walk waived when s_pref is 3 (three-storey curtain forms defence).
"""
from __future__ import annotations

import random
from typing import Any

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from . import geometry as G
from . import tower_rooms
from .geometry import corner_drum, round_tower, shared_segment_point
from .strips import (GALLERY_DEPTH, GRAMMAR_MIN_W, LODGING_AREA, SMALL_MIN_W,
                     slice_run, state_area, state_run)

BAND = (2, 3)
COURT_MIN = 20.0
COURT_MAX = 40.0          # nav cap: assemble.audit fails a court over 40 m
HALL_MIN_AREA_T4 = 200.0  # F_min at tier 4
HALL_MIN_AREA_T5 = 240.0  # F_min at tier 5
GATE_W = 3.6
SCREENS_W = 2.6
LONG_GALLERY_DEPTH = 4.5

DEFAULT_OPTIONAL = {
    "bathhouse": 0.4,
    "chapel_second": 0.35,
    "dairy": 0.7,
    "kennels": 0.45,
    "muniment_room": 0.4,
    "oratory": 0.5,
    "parlour": 0.5,
    "pleasance": 0.3,
    "servants_hall": 0.7,
    "smithy": 0.7,
    "stables": 0.8,
    "steward_room": 0.6,
    "still_room": 0.6,
    "study": 0.6,
    "treasury": 0.5,
    "well_chamber": 0.6,
    "withdrawing_chamber": 0.7,
}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w}
    except Exception:
        return dict(DEFAULT_OPTIONAL)


def _filler_req() -> dict[str, Any]:
    return {
        "kind": "guest_chamber",
        "label": None,
        "owners": [],
        "beds": [["Bed", 1]],
        "near": "lodging_range",
        "z": None,
    }


class _Side:
    """One side of a range in (u, v): u runs along the range axis, v is across."""

    __slots__ = ("key", "horiz", "out", "sign", "depth", "u0", "u1")

    def __init__(self, key: str, horiz: bool, out: float, sign: float,
                 depth: float, u0: float, u1: float):
        self.key, self.horiz, self.out, self.sign = key, horiz, out, sign
        self.depth, self.u0, self.u1 = depth, u0, u1

    def rect(self, u0: float, u1: float, v0: float, v1: float) -> tuple[float, float, float, float]:
        a = self.out + self.sign * v0
        b = self.out + self.sign * v1
        lo, hi = (a, b) if a <= b else (b, a)
        if self.horiz:
            return (round(u0, 3), round(lo, 3), round(u1, 3), round(hi, 3))
        return (round(lo, 3), round(u0, 3), round(hi, 3), round(u1, 3))

    @property
    def run(self) -> float:
        return self.u1 - self.u0


# --- THE PIVOT --------------------------------------------------------------
# The user, 2026-09-21: *"the multiwards are always rectangular. What if there
# is a chance for the centre to sometimes pivot by several degrees, one way or
# another?"*
#
# Three wards in a straight line south to north is what made every multi-ward
# read the same.
#
# THE PIVOT POINT IS IN THE MIDDLE WARD, not at the cross-range. The user,
# shown the first cut of this — which turned the ward beyond the upper gate
# and left the cross-range's own rooms as trapezoids: *"shouldn't we pivot the
# SPACE in the courtyard rather than the big rooms themselves?"* So the whole
# upper block — the cross-range itself, the upper ward and its side ranges,
# the hall range, the kitchen court and the north stair towers — is carried
# round RIGIDLY as one piece about the middle of the cross-range's own SOUTH
# face, and every room in it keeps the square corners it was laid with. The
# cross-range stays straight and stays square to the upper ward.
#
# WHAT BENDS IS THE MIDDLE WARD'S COURT. Its north edge is the turned
# cross-range's south face, so it becomes a wedge: a triangular sliver of yard
# opens on the side the block lifts away and closes on the side it dips. The
# middle ward's own side ranges are not touched — they stay straight, and the
# turn is clamped so the block never comes down on one.
#
# It is a POST-PASS, and that is deliberate: the cross-range's south face is a
# clean cut through the plan (nothing straddles it; the keep's drum is
# tangent to it and no more), so every room north of it can be carried round
# and both halves keep every internal wall they had.
#
# No rng draw: the angle is a crc of the plan seed, like the curtain's rolls.
PIVOT_P = 0.50              # p a multi-ward is not straight
# THE ANGLE IS NOT ALWAYS THE SAME. The user: *"Is the angle always the same?
# I'd like to see some subtle angles and some harsh ones too."* A weighted
# spread rather than a uniform band: most turns are the eight or ten degrees
# a surveyor would blame on the ground, a fifth of them a deliberate dog-leg,
# and a few seeds in fifty a hard crank of thirty-five. The clamps below cut
# the tail down where the ground will not take it.
PIVOT_DEG_KNOTS = ((0.00, 4.0), (0.20, 7.0), (0.55, 10.0), (0.78, 14.0),
                   (0.92, 21.0), (1.00, 35.0))
PIVOT_MIN_DEG = 4.0         # under this the turn is not worth the joint
PIVOT_W_CAP = 34.0          # the widest an upper ward that means to turn is built
PIVOT_COURT_CAP = 39.0      # a turned court's AABB against assemble's 40 m
PIVOT_MID_MIN = 6.0         # the middle ward keeps this much yard on the pinched side
PIVOT_STEP = 0.5            # how finely the clamps step the angle down


def _pivot_rolled(seed: int) -> bool:
    """Whether this castle means to turn. Asked BEFORE the wards are sized —
    a 38 m court cannot be turned a single degree without its bounding box
    breaking the 40 m nav cap, so a castle that means to turn is built a
    little narrower. A crc of the plan seed, never a draw."""
    import zlib
    return (zlib.crc32(f"{seed}:mwpivot:apply".encode()) & 0xFFFFFFFF) % 10000         < int(PIVOT_P * 10000)


def _pivot(d, courts: list, massing: list, seed: int, line: float, x_mid: float,
           mid: dict, style: dict) -> float:
    """Turn everything north of ``line`` rigidly about (``x_mid``, ``line``)
    and bend the middle ward's court to meet it. Returns the angle in
    degrees, 0.0 when the plan stays straight. ALL OR NOTHING: every clamp is
    settled before a single room moves.

    ``mid`` describes the court that becomes the wedge: ``key`` (its room),
    ``court_i`` (its entry in ``courts``), ``x0``/``x1`` (its flanks) and
    ``y0`` (its south edge)."""
    import math
    import os as _os
    import zlib

    from shapely import affinity
    from shapely.geometry import Polygon
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    from . import polyrooms as _P
    from .strips import (ASPECT_EXEMPT, ASPECT_MIN, NARROW_EXEMPT, SMALL_KINDS,
                         SMALL_MIN_W, weighted)

    def crc(what: str) -> int:
        return zlib.crc32(f"{seed}:mwpivot:{what}".encode()) & 0xFFFFFFFF

    def _why(msg):
        if _os.environ.get("MW_PIVOT_DEBUG"):
            print(f"[mwpivot] {msg}")
        return 0.0

    if crc("apply") % 10000 >= int(PIVOT_P * 10000):
        return 0.0

    court_room = d.by_key.get(mid["key"])
    if court_room is None:
        return 0.0
    x0_m, x1_m, y0_m = float(mid["x0"]), float(mid["x1"]), float(mid["y0"])

    def y_lo(r):
        return min([r["rect"][1], r["rect"][3]] + [q[1] for q in (r.get("poly") or [])])

    def y_hi(r):
        return max([r["rect"][1], r["rect"][3]] + [q[1] for q in (r.get("poly") or [])])

    north = [r for r in d.rooms if y_lo(r) >= line - 1e-6]
    n_keys = {id(r) for r in north}
    south = [r for r in d.rooms if id(r) not in n_keys]
    if not north:
        return 0.0
    # NOTHING MAY STRADDLE THE LINE, and nothing north of it may already be
    # turned: either would make the carry a shear rather than a rotation.
    for r in north:
        if abs(float(r.get("yaw", 0.0) or 0.0)) > 1e-9:
            return _why(f"{r['key']} north of the line is already turned")
    for r in south:
        if y_hi(r) > line + 1e-6:
            return _why(f"{r['key']} ({r['kind']} z{r['z']}) straddles the line "
                        f"{y_lo(r):.2f}..{y_hi(r):.2f} vs {line:.2f}")

    deg = rolled = weighted((crc("deg") % 1000) / 999.0, PIVOT_DEG_KNOTS)
    sgn = -1.0 if crc("sign") % 2 else 1.0

    # CLAMP 1: a turned court's bounding box must still clear assemble's 40 m
    # nav cap, on both axes. A yard too big to turn whole is CUT rather than
    # the turn given up — the cap is on one entry of ``plan["courts"]``, which
    # is a nav hint, not on the yard a body sees (the curtain already bands
    # its baileys this way). A 34 x 26 upper ward turns thirty-five degrees
    # as two abutting halves and not one degree as a whole.
    turned_courts = [i for i, c in enumerate(courts)
                     if not isinstance(c[0], (list, tuple)) and c[1] >= line - 1e-6]

    def _fits(w_c: float, l_c: float, th_: float) -> bool:
        return (w_c * math.cos(th_) + l_c * math.sin(th_) <= PIVOT_COURT_CAP
                and l_c * math.cos(th_) + w_c * math.sin(th_) <= PIVOT_COURT_CAP)

    splits: dict[int, int] = {}
    while deg > PIVOT_MIN_DEG - 1e-9:
        th_ = math.radians(deg)
        splits = {}
        for i in turned_courts:
            c = courts[i]
            w_c, l_c = c[2] - c[0], c[3] - c[1]
            for n_ in (1, 2, 3):
                if _fits(w_c / n_ if w_c >= l_c else w_c,
                         l_c if w_c >= l_c else l_c / n_, th_):
                    splits[i] = n_
                    break
            else:
                break
        if len(splits) == len(turned_courts):
            break
        deg -= PIVOT_STEP
    else:
        return _why(f"no turned yard clears the nav cap, cut three ways (rolled {rolled:.1f})")
    after1 = deg

    # CLAMP 2: the wedge. The middle ward is pinched on the side the block
    # dips and stretched on the other; it keeps PIVOT_MID_MIN of yard on the
    # pinched flank and stays under the nav cap on the stretched one.
    half = max(x_mid - x0_m, x1_m - x_mid)
    depth_mid = line - y0_m
    if half > 0.1:
        deg = min(deg, math.degrees(math.atan2(max(0.0, depth_mid - PIVOT_MID_MIN), half)))
        deg = min(deg, math.degrees(math.atan2(max(0.0, PIVOT_COURT_CAP - depth_mid), half)))
    if deg < PIVOT_MIN_DEG - 1e-9:
        return _why(f"the middle ward's own depth clamps the turn to {deg:.1f} deg")
    after2 = deg

    # --- the geometry of one candidate angle --------------------------------
    static: dict[int, object] = {}
    for r in south:
        if r is court_room:
            continue
        z = int(r["z"])
        static[z] = (G.shape_of(r) if z not in static
                     else unary_union([static[z], G.shape_of(r)]))
    moving: dict[int, object] = {}
    for r in north:
        z = int(r["z"])
        moving[z] = (G.shape_of(r) if z not in moving
                     else unary_union([moving[z], G.shape_of(r)]))

    def wedge_for(deg_: float):
        """The middle ward's court at this angle: its north edge is the
        turned block's own south face, taken through the two points that face
        actually lands on so the court and the cross-range stay collinear to
        the last decimal, and run out to the ward's flanks."""
        th_ = math.radians(sgn * deg_)
        cs_, sn_ = math.cos(th_), math.sin(th_)

        def t_(x, y):
            dx_, dy_ = x - x_mid, y - line
            return (round(x_mid + dx_ * cs_ - dy_ * sn_, 3),
                    round(line + dx_ * sn_ + dy_ * cs_, 3))

        ax, ay = t_(x0_m, line)
        bx, by = t_(x1_m, line)
        if abs(bx - ax) < 1e-6:
            return None
        sl = (by - ay) / (bx - ax)
        return Polygon([(x0_m, y0_m), (x1_m, y0_m),
                        (x1_m, ay + (x1_m - ax) * sl),
                        (x0_m, ay + (x0_m - ax) * sl)])

    def _floor(r) -> float:
        """The least run a room on the joint may be shortened to and still
        keep the width and proportion laws."""
        kind = r.get("kind")
        f = (1.25 if kind in NARROW_EXEMPT
             else SMALL_MIN_W if kind in SMALL_KINDS else GRAMMAR_MIN_W)
        if kind not in ASPECT_EXEMPT and not r.get("poly"):
            f = max(f, ASPECT_MIN * (r["rect"][2] - r["rect"][0]) + 0.05)
        return f

    def clear(deg_: float):
        """The turn at this angle, or None. THE CLOSING SIDE: where the block
        comes down on a range of the middle ward, that range is SHORTENED to
        meet the turned face rather than the turn being given up — the user:
        *"shorten that range (drop its last cell into the court ring) or end
        it in a wedge Turn room against the rotated face"*. Only a room whose
        north face IS the line may lose ground, and only down to its own
        floor. Returns ``(wedge, {id(room): new north face})``."""
        w_ = wedge_for(deg_)
        if w_ is None or not w_.is_valid or w_.area < 1.0:
            return None
        rots = {z: affinity.rotate(mv, sgn * deg_, origin=(x_mid, line))
                for z, mv in moving.items()}
        # validate_plan fails a 0.05 m^2 overlap, so the trim is settled
        # against a tenth of that and then set back another five centimetres:
        # a bisection that converges ON the limit lands exactly on it.
        tol = 0.005
        if 0 in rots and rots[0].intersection(w_).area > 0.02:
            return None
        trims: dict[int, float] = {}
        for r in south:
            if r is court_room:
                continue
            rot = rots.get(int(r["z"]))
            if rot is None or rot.intersection(G.shape_of(r)).area <= tol:
                continue
            if r.get("poly") or abs(float(r.get("yaw", 0.0) or 0.0)) > 1e-9:
                return None
            if abs(y_hi(r) - line) > 1e-6:
                return None         # not a room standing on the joint
            x0r, x1r = r["rect"][0], r["rect"][2]
            y0r = min(r["rect"][1], r["rect"][3])
            lo, hi = y0r + _floor(r) + 0.05, line
            if lo >= hi or sbox(x0r, y0r, x1r, lo).intersection(rot).area > tol:
                return None         # even the stub of it is under the block
            for _ in range(18):
                m_ = (lo + hi) / 2.0
                if sbox(x0r, y0r, x1r, m_).intersection(rot).area > tol:
                    hi = m_
                else:
                    lo = m_
            trims[id(r)] = round(lo - 0.05, 3)
        return w_, trims

    got = None
    while deg >= PIVOT_MIN_DEG - 1e-9:
        got = clear(deg)
        if got is not None:
            break
        deg -= PIVOT_STEP
    if got is None:
        return _why("no angle over the floor clears the middle ward's own ranges")
    wedge, trims = got
    if _os.environ.get("MW_PIVOT_DEBUG"):
        print(f"[mwpivot] rolled {rolled:.1f} -> clamp1 {after1:.1f} -> "
              f"clamp2 {after2:.1f} -> clear {deg:.1f}; splits {splits}; "
              f"{len(trims)} range(s) shortened")

    deg *= sgn
    th = math.radians(deg)
    cs, sn = math.cos(th), math.sin(th)

    def turn(x: float, y: float) -> tuple[float, float]:
        dx_, dy_ = x - x_mid, y - line
        return (round(x_mid + dx_ * cs - dy_ * sn, 3),
                round(line + dx_ * sn + dy_ * cs, 3))

    # A room with a poly has the POLY carried (``geometry.shape_of`` reads the
    # poly and ignores the yaw) and its furnishing rect re-inscribed; a plain
    # rect carries the angle as yaw about the pivot, its rect becoming its own
    # local frame, which is what every furnisher already reads.
    carried: list[tuple[dict, list, tuple]] = []
    for r in north:
        if not r.get("poly"):
            continue
        poly = [list(turn(float(x), float(y))) for x, y in r["poly"]]
        box_ = _P.inscribed_box(Polygon([(p[0], p[1]) for p in poly]), clear=0.05)
        if box_ is None or min(box_[2] - box_[0], box_[3] - box_[1]) < 1.25:
            return _why(f"{r['key']} turned has no furnishing rect")
        carried.append((r, poly, tuple(round(float(v), 3) for v in box_)))

    # ---- nothing has moved until here --------------------------------------
    for r in north:
        if not r.get("poly"):
            r["yaw"] = round(deg, 4)
            r["pivot"] = [round(x_mid, 3), round(line, 3)]
    for r, poly, box_ in carried:
        r["poly"] = poly
        r["rect"] = box_
    for r in south:
        if id(r) in trims:
            r["rect"] = [r["rect"][0], min(r["rect"][1], r["rect"][3]),
                         r["rect"][2], trims[id(r)]]
    # THE MIDDLE WARD IS THE WEDGE
    w_pts = [[round(x, 3), round(y, 3)] for x, y in wedge.exterior.coords[:-1]]
    court_room["poly"] = w_pts
    court_room["rect"] = [round(v, 3) for v in wedge.bounds]

    def _cut(c, n: int) -> list:
        """A court rect into ``n`` abutting parts across its longer axis."""
        if n <= 1:
            return [list(c)]
        if c[2] - c[0] >= c[3] - c[1]:
            step = (c[2] - c[0]) / n
            return [[c[0] + k * step, c[1], c[0] + (k + 1) * step, c[3]] for k in range(n)]
        step = (c[3] - c[1]) / n
        return [[c[0], c[1] + k * step, c[2], c[1] + (k + 1) * step] for k in range(n)]

    out_courts: list = []
    for i, c in enumerate(courts):
        if i == int(mid["court_i"]):
            out_courts.append(w_pts)
        elif i in turned_courts:
            for part in _cut(c, splits.get(i, 1)):
                out_courts.append([list(turn(part[0], part[1])), list(turn(part[2], part[1])),
                                   list(turn(part[2], part[3])), list(turn(part[0], part[3]))])
        else:
            out_courts.append(c)
    courts[:] = out_courts
    # a massing block has no yaw, so a turned range keeps its bbox
    for m in massing:
        if m["y1"] < line - 1e-6:
            continue
        pts = [turn(m["x1"], m["y1"]), turn(m["x2"], m["y1"]),
               turn(m["x2"], m["y2"]), turn(m["x1"], m["y2"])]
        m["x1"] = round(min(p[0] for p in pts), 3)
        m["y1"] = round(min(p[1] for p in pts), 3)
        m["x2"] = round(max(p[0] for p in pts), 3)
        m["y2"] = round(max(p[1] for p in pts), 3)
    style["pivot_deg"] = round(deg, 2)
    return deg


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict in the multi-ward castle's local frame (un-mirrored, un-centred;
    assemble.finish mirrors, centres, and stamps edges)."""
    from db.castle_plan import (
        GROUNDS_SIZE_BY_TIER,
        GUEST_THEMES,
        PLAN_VERSION,
        _Draft,
        _chamber_name,
        _first_name,
        _room_role,
    )

    tier = int(manifest["tier"])
    arch_tier = tier
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison
    dorms = list(dorms)

    if not dorms:
        # servant_dorm is an essential requirement
        dorms = [{
            "kind": "servant_dorm",
            "label": "Servants' Dormitory",
            "owners": [],
            "beds": [["Cot", 4]],
            "near": "kitchen",
            "z": None,
        }]
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2

    lord_name = _first_name(names.get(lord_req["owners"][0])) if lord_req and lord_req.get("owners") else None
    lord_cradles = lord_req.get("cradles", 0) if lord_req else 0

    # --- 1. ROLLS in strict fixed order --------------------------------------
    # 1. mirror
    mirror = rng.random() < 0.5

    # 2. s_pref: storey preference (2 or 3)
    s_pref = rng.choice((2, 2, 3))

    # 3. keep side: west or east side of middle ward
    keep_side = rng.choice(("W", "E"))

    # 4. ward sizes and depths
    d_gate = round(rng.uniform(7.4, 8.2), 1)
    d_cross1 = round(rng.uniform(7.4, 8.2), 1)
    d_cross2 = round(rng.uniform(7.4, 8.2), 1)
    d_hall = round(rng.uniform(8.8, 9.6), 1)
    d_west = round(rng.uniform(9.5, 10.2), 1)
    d_east = round(rng.uniform(9.5, 10.2), 1)

    keep_size = round(rng.uniform(15.0, 17.5), 1)
    l_mid = keep_size

    w_serv = 4.2
    screens_w = 2.8
    hall_min = state_area("great_hall", tier, LODGING_AREA)
    needed_hall_w = hall_min / d_hall
    base_w = round(rng.uniform(33.0, 36.0), 1)
    w_court = min(PIVOT_W_CAP if _pivot_rolled(seed) else 38.0,
                  max(base_w, round(needed_hall_w + w_serv + screens_w + 0.5, 1)))

    l_lower = round(rng.uniform(24.0, 27.0), 1)
    l_upper = round(rng.uniform(25.0, 28.0), 1)

    # 5. which side takes the state suite vs the long gallery
    state_side = rng.choice(("W", "E"))
    lg_side = "E" if state_side == "W" else "W"

    # 6. optional rooms drawn by weights
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights.get(k, 0.5) for k in sorted(weights.keys())}

    # 7. style (as arch_tower; moat p 0.6)
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.6,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2)) if rng.random() < p],
        "faith": faith_id,
    }
    is_round = (style["tower_shape"] == "round")
    drum_ap = round(rng.uniform(0.7, 0.9) * max(d_west, d_east), 3) if is_round else round(max(d_west, d_east) / 2.0, 3)

    # Grow lower and upper ward lengths if needed for chamber run
    floors_available = 1 if s_pref == 2 else 2
    chamber_run_needed = dem.chamber_run_m * 1.35
    run_per_floor = (l_lower * 2.0 + l_mid * 1.0 + l_upper * 1.5 + w_court * 1.5)
    while (run_per_floor * floors_available < chamber_run_needed * 0.95
           and l_lower < 36.0 and l_upper < 36.0):
        l_lower = round(min(36.0, l_lower + 2.0), 1)
        l_upper = round(min(36.0, l_upper + 2.0), 1)
        run_per_floor = (l_lower * 2.0 + l_mid * 1.0 + l_upper * 1.5 + w_court * 1.5)

    # --- Coordinates Setup ---------------------------------------------------
    x_w = 0.0
    x_e = w_court
    x_mid = round(w_court / 2.0, 3)

    # Y-axis intervals South to North
    y_gate_s = 0.0
    y_gate_n = d_gate
    y_lower_s = y_gate_n
    y_lower_n = round(y_lower_s + l_lower, 3)
    y_cross1_s = y_lower_n
    y_cross1_n = round(y_cross1_s + d_cross1, 3)
    y_mw_s = y_cross1_n
    y_mw_n = round(y_mw_s + l_mid, 3)
    y_cross2_s = y_mw_n
    y_cross2_n = round(y_cross2_s + d_cross2, 3)
    y_upper_s = y_cross2_n
    y_upper_n = round(y_upper_s + l_upper, 3)
    y_hall_s = y_upper_n
    y_hall_n = round(y_hall_s + d_hall, 3)

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    # Queue of chambers to place
    fam = [c for c in chambers if c["kind"] == "canopy_chamber"]
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    lodgings = [c for c in chambers if c["kind"] == "lodging_chamber"]
    guests = [c for c in chambers if c["kind"] == "guest_chamber"]
    sundry = [c for c in chambers if c["kind"] not in (
        "canopy_chamber", "officer_chamber", "lodging_chamber", "guest_chamber"
    )]
    queue_all = fam + officers + lodgings + sundry + guests

    # Helper for dealing chambers into a strip
    def deal_chambers(z: int, side: _Side, u_from: float, u_to: float,
                      v0: float, v1: float, prefix: str, queue: list,
                      gallery_key: str, fill: bool = True) -> int:
        L = u_to - u_from
        depth = abs(v1 - v0)
        min_w = max(GRAMMAR_MIN_W, round(depth * 0.56, 2))
        if L < min_w:
            return 0
        max_k = int(L // min_w)
        if max_k == 0:
            return 0

        cell_pref_floor = max(4.0, round(depth / 1.7, 2))
        max_span = round(depth / 0.55, 2)

        reqs = []
        wants = []
        while queue:
            req = queue[0]
            pref = CHAMBER_PREF_W.get(req["kind"], 4.0)
            w = max(pref, cell_pref_floor)
            if (len(wants) + 1) * min_w <= L and (sum(wants) + min(w, cell_pref_floor) <= L + 0.5 or len(wants) == 0):
                queue.pop(0)
                reqs.append(req)
                wants.append(w)
            else:
                break

        if fill:
            if not reqs:
                # Genuinely empty strip: fill with reserved guest chambers
                n_fill = max(1, int(round(L / cell_pref_floor)))
                if n_fill * min_w > L:
                    n_fill = int(L // min_w)
                n_fill = min(n_fill, max_k)
                for _ in range(n_fill):
                    reqs.append(_filler_req())
                    wants.append(cell_pref_floor)
            else:
                # Widen already placed rooms; only add filler room if ample length remains or rooms too wide
                while ((L - sum(wants) >= cell_pref_floor) or (len(wants) > 0 and L / len(wants) > max_span)) and ((len(wants) + 1) * min_w <= L):
                    reqs.append(_filler_req())
                    wants.append(cell_pref_floor)

        spans = slice_run((u_from, u_to), wants, min_w)
        if spans is None:
            step = L / len(wants)
            spans = [(round(u_from + i * step, 3), round(u_from + (i + 1) * step, 3))
                     for i in range(len(wants))]
            spans[-1] = (spans[-1][0], round(u_to, 3))

        n = 0
        for req, (u0, u1) in zip(reqs, spans):
            key = f"{prefix}{n}"
            r_name = _chamber_name(req, names, themes, theme_i)
            # Ensure name law words never appear in generated chamber names
            for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
                if word.lower() in r_name.lower():
                    r_name = r_name.replace(word, "Chamber")
            d.room(key, r_name, z,
                   side.rect(u0, u1, v0, v1), _room_role(req["kind"]),
                   "outer", beds=[tuple(b) for b in req["beds"]],
                   owners=req["owners"], cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=3 if req["kind"] == "canopy_chamber" else 2,
                   fancy=2 if req["kind"] == "canopy_chamber" else 0)
            d.door(gallery_key, key)
            n += 1
        return n

    # --- COURTS --------------------------------------------------------------
    courts: list[list[float]] = []

    # 1. Lower Ward (Courtyard)
    court_lower_rect = [x_w, y_lower_s, x_e, y_lower_n]
    d.room("courtyard", "Courtyard", 0, court_lower_rect, "courtyard", "none")
    courts.append(court_lower_rect)

    # 2. Middle Ward
    court_mid_rect = [x_w, y_mw_s, x_e, y_mw_n]
    d.room("middle_ward", "Middle Ward", 0, court_mid_rect, "inner_court", "none")
    courts.append(court_mid_rect)

    # 3. Upper Ward
    court_upper_rect = [x_w, y_upper_s, x_e, y_upper_n]
    d.room("upper_ward", "Upper Ward", 0, court_upper_rect, "inner_court", "none")
    courts.append(court_upper_rect)

    # 4. Kitchen Court (Service Court, 12-16 m, behind hall's low end on west)
    d_kc = 4.5
    kc_w = round(rng.uniform(12.0, 15.0), 1)
    kc_l = round(rng.uniform(13.0, 16.0), 1)
    kc_x_east = round(x_w - d_west, 3)
    kc_x_court_e = round(kc_x_east - d_kc, 3)
    kc_x_court_w = round(kc_x_court_e - kc_w, 3)
    kc_x_west = round(kc_x_court_w - d_kc, 3)
    kc_y_north = y_upper_n
    kc_y_court_n = round(kc_y_north - d_kc, 3)
    kc_y_court_s = round(kc_y_court_n - kc_l, 3)
    kc_y_south = round(kc_y_court_s - d_kc, 3)

    kc_court_rect = [kc_x_court_w, kc_y_court_s, kc_x_court_e, kc_y_court_n]
    d.room("service_court", "Service Court", 0, kc_court_rect, "kitchen_court", "none")
    courts.append(kc_court_rect)

    # --- Z 0: SIX STAIR TOWERS -----------------------------------------------
    sw_rect = (round(x_w - d_west, 3), 0.0, x_w, d_gate)
    se_rect = (x_e, 0.0, round(x_e + d_east, 3), d_gate)
    mw_w_rect = (round(x_w - d_west, 3), y_cross1_s, x_w, y_cross1_n)
    mw_e_rect = (x_e, y_cross1_s, round(x_e + d_east, 3), y_cross1_n)
    nw_rect = (round(x_w - d_west, 3), y_upper_n, x_w, y_hall_n)
    ne_rect = (x_e, y_upper_n, round(x_e + d_east, 3), y_hall_n)

    if is_round:
        poly_sw, rect_sw, bbox_sw = corner_drum(sw_rect, "SW", drum_ap)
        poly_se, rect_se, bbox_se = corner_drum(se_rect, "SE", drum_ap)
        poly_nw, rect_nw, bbox_nw = corner_drum(nw_rect, "NW", drum_ap)
        poly_ne, rect_ne, bbox_ne = corner_drum(ne_rect, "NE", drum_ap)

        import math
        from shapely.geometry import Polygon, box

        h_cr1 = y_cross1_n - y_cross1_s
        R_mw = max(float(drum_ap) / math.cos(math.pi / 16), h_cr1 / 2.0 * 1.05)
        cy_mw = round((y_cross1_s + y_cross1_n) / 2.0, 3)

        ring_w = [(x_w + R_mw * math.cos(2 * math.pi * i / 16), cy_mw + R_mw * math.sin(2 * math.pi * i / 16)) for i in range(16)]
        shape_w = Polygon(ring_w).intersection(box(x_w - 50.0, y_cross1_s, x_w, y_cross1_n))
        coords_w = list(shape_w.exterior.coords)[:-1]
        if not shape_w.exterior.is_ccw:
            coords_w = coords_w[::-1]
        poly_mw_w = [[round(x, 3), round(y, 3)] for x, y in coords_w]
        xs_mw_w = [p[0] for p in poly_mw_w]; ys_mw_w = [p[1] for p in poly_mw_w]
        rect_mw_w = [round(x_w - d_west, 3), y_cross1_s, x_w, y_cross1_n]
        bbox_mw_w = [round(min(xs_mw_w), 3), round(min(ys_mw_w), 3), round(max(xs_mw_w), 3), round(max(ys_mw_w), 3)]

        ring_e = [(x_e + R_mw * math.cos(2 * math.pi * i / 16), cy_mw + R_mw * math.sin(2 * math.pi * i / 16)) for i in range(16)]
        shape_e = Polygon(ring_e).intersection(box(x_e, y_cross1_s, x_e + 50.0, y_cross1_n))
        coords_e = list(shape_e.exterior.coords)[:-1]
        if not shape_e.exterior.is_ccw:
            coords_e = coords_e[::-1]
        poly_mw_e = [[round(x, 3), round(y, 3)] for x, y in coords_e]
        xs_mw_e = [p[0] for p in poly_mw_e]; ys_mw_e = [p[1] for p in poly_mw_e]
        rect_mw_e = [x_e, y_cross1_s, round(x_e + d_east, 3), y_cross1_n]
        bbox_mw_e = [round(min(xs_mw_e), 3), round(min(ys_mw_e), 3), round(max(xs_mw_e), 3), round(max(ys_mw_e), 3)]

        corner_polys = {
            "SW": (poly_sw, rect_sw),
            "SE": (poly_se, rect_se),
            "MW_W": (poly_mw_w, rect_mw_w),
            "MW_E": (poly_mw_e, rect_mw_e),
            "NW": (poly_nw, rect_nw),
            "NE": (poly_ne, rect_ne),
        }
    else:
        corner_polys = {}
        bbox_sw = sw_rect
        bbox_se = se_rect
        bbox_mw_w = mw_w_rect
        bbox_mw_e = mw_e_rect
        bbox_nw = nw_rect
        bbox_ne = ne_rect

    corner_rects = {
        "SW": sw_rect,
        "SE": se_rect,
        "MW_W": mw_w_rect,
        "MW_E": mw_e_rect,
        "NW": nw_rect,
        "NE": ne_rect,
    }

    def make_stair(key: str, name: str, z: int, corner: str):
        if is_round:
            poly, rect = corner_polys[corner]
            r = d.room(key, name, z, rect, "stairs", "none")
            r["poly"] = poly
            return r
        return d.room(key, name, z, corner_rects[corner], "stairs", "none")

    def _door_to_tower(gk: str, tk: str, z: int):
        t_room = d.by_key.get(tk)
        g_room = d.by_key.get(gk)
        if not t_room or not g_room:
            return
        if G.has_shape(t_room) or G.has_shape(g_room):
            pt = G.shared_segment_point(g_room, t_room, min_span=0.9)
            pt_rev = G.shared_segment_point(t_room, g_room, min_span=0.9)
        else:
            pt = G.door_point(g_room["rect"], t_room["rect"], min_span=0.9)
            pt_rev = G.door_point(t_room["rect"], g_room["rect"], min_span=0.9)
        if pt and pt_rev:
            if not any((dd["a"] == gk and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == gk) for dd in d.doors):
                d.door(gk, tk)
            return
        # If gallery doesn't touch (e.g. round tower), door an adjacent chamber on this storey
        gk_doors = [dd["b"] if dd["a"] == gk else dd["a"] for dd in d.doors if dd["a"] == gk or dd["b"] == gk]
        for rk in gk_doors:
            r = d.by_key.get(rk)
            if r and r["z"] == z and r["key"] not in (tk, gk):
                pt = G.shared_segment_point(t_room, r, min_span=0.9) if (G.has_shape(t_room) or G.has_shape(r)) else G.door_point(t_room["rect"], r["rect"], min_span=0.9)
                if pt:
                    if not any((dd["a"] == r["key"] and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == r["key"]) for dd in d.doors):
                        d.door(r["key"], tk)
                    return
        for r in d.rooms:
            if r["z"] == z and r["key"] not in (tk, gk) and not r["kind"].endswith("court") and r["kind"] != "courtyard":
                pt = G.shared_segment_point(t_room, r, min_span=0.9) if (G.has_shape(t_room) or G.has_shape(r)) else G.door_point(t_room["rect"], r["rect"], min_span=0.9)
                if pt:
                    if not any((dd["a"] == r["key"] and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == r["key"]) for dd in d.doors):
                        d.door(r["key"], tk)
                    return

    make_stair("stair_sw_0", "Southwest Tower Stair", 0, "SW")
    make_stair("stair_se_0", "Southeast Tower Stair", 0, "SE")
    make_stair("stair_mw_w_0", "Middle West Tower Stair", 0, "MW_W")
    make_stair("stair_mw_e_0", "Middle East Tower Stair", 0, "MW_E")
    make_stair("stair_nw_0", "Northwest Tower Stair", 0, "NW")
    make_stair("stair_ne_0", "Northeast Tower Stair", 0, "NE")

    # --- Z 0: SOUTH GATE RANGE -----------------------------------------------
    gw2 = round(GATE_W / 2.0, 3)
    gate_rect = (round(x_mid - gw2, 3), 0.0, round(x_mid + gw2, 3), d_gate)
    d.room("gate_passage", "Gate Passage", 0, gate_rect, "gate_passage", "none")
    d.door("gate_passage", "courtyard")

    # Guard Room, Gaol, Barracks & Porter's Lodge
    guard_w = 4.5
    gaol_w = 3.2
    x_g0 = round(x_mid + gw2, 3)
    x_g1 = round(x_g0 + guard_w, 3)
    x_g2 = round(x_g1 + gaol_w, 3)
    x_g3 = x_e

    # Guard room (east of gate passage)
    d.room("guard_room", "Guard Room", 0, (x_g0, 0.0, x_g1, d_gate),
           "guard_room", "court", beds=[("Bunk Bed", min(bunks, 4))],
           owners=garrison[:min(len(garrison), 8)], privacy=1)
    d.door("gate_passage", "guard_room")
    d.door("guard_room", "courtyard")

    # Gaol (locked gate door dc 15 off guard room)
    d.room("gaol", "Gaol", 0, (x_g1, 0.0, x_g2, d_gate), "gaol", "none", privacy=2)
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    if bunks <= 8:
        # West of gate passage: Porter's Lodge
        porter_rect = (x_w, 0.0, round(x_mid - gw2, 3), d_gate)
        d.room("porter_lodge", "Porter's Lodge", 0, porter_rect, "porter_lodge", "court")
        d.door("porter_lodge", "courtyard")
        d.door("gate_passage", "porter_lodge")
        d.door("porter_lodge", "stair_sw_0")

        # Barracks on east (width >= 5.5 m >= 4.5 m)
        d.room("barracks", "Garrison Barracks", 0, (x_g2, 0.0, x_g3, d_gate),
               "barracks", "court", beds=[("Bunk Bed", max(1, bunks - 4))],
               owners=garrison[8:], privacy=1)
        d.door("barracks", "courtyard")
        d.door("barracks", "stair_se_0")
    else:
        # Two barracks rooms: barracks_1 on west, barracks_2 on east (both >= 4.5 m)
        porter_w = 4.2
        x_b1 = round(x_mid - gw2 - porter_w, 3)
        rem_bunks = bunks - 4
        b1 = (rem_bunks + 1) // 2
        b2 = max(1, rem_bunks - b1)

        d.room("barracks_1", "Garrison Barracks", 0, (x_w, 0.0, x_b1, d_gate),
               "barracks", "court", beds=[("Bunk Bed", b1)],
               owners=garrison[8:8 + b1 * 2], privacy=1)
        d.door("barracks_1", "courtyard")
        d.door("barracks_1", "stair_sw_0")

        porter_rect = (x_b1, 0.0, round(x_mid - gw2, 3), d_gate)
        d.room("porter_lodge", "Porter's Lodge", 0, porter_rect, "porter_lodge", "court")
        d.door("porter_lodge", "courtyard")
        d.door("gate_passage", "porter_lodge")
        d.door("porter_lodge", "barracks_1")

        d.room("barracks_2", "Lower Barracks", 0, (x_g2, 0.0, x_g3, d_gate),
               "barracks", "court", beds=[("Bunk Bed", b2)],
               owners=garrison[8 + b1 * 2:], privacy=1)
        d.door("barracks_2", "courtyard")
        d.door("barracks_2", "stair_se_0")

    # --- Z 0: LOWER WARD SIDE RANGES -----------------------------------------
    # West Side Range: Stables, Mews, Armoury, Smithy, Lodging cells
    side_lw_w = _Side("LW_W", False, x_w - d_west, 1.0, d_west, y_lower_s, y_lower_n)
    w_cur = y_lower_s

    # Stables
    stables_l = 6.5
    d.room("stables", "Stables", 0, side_lw_w.rect(w_cur, w_cur + stables_l, 0.0, d_west),
           "stables", "court")
    d.door("stables", "courtyard")
    w_cur += stables_l

    # Royal Mews
    mews_l = 4.5
    d.room("mews", "Royal Mews", 0, side_lw_w.rect(w_cur, w_cur + mews_l, 0.0, d_west),
           "mews", "court")
    d.door("mews", "courtyard")
    w_cur += mews_l

    # Armoury
    armoury_l = 4.5
    d.room("armoury", "Armoury", 0, side_lw_w.rect(w_cur, w_cur + armoury_l, 0.0, d_west),
           "armoury", "court")
    d.door("armoury", "courtyard")
    w_cur += armoury_l

    # Smithy
    smithy_l = 4.5
    d.room("smithy", "Smithy", 0, side_lw_w.rect(w_cur, w_cur + smithy_l, 0.0, d_west),
           "smithy", "court")
    d.door("smithy", "courtyard")
    w_cur += smithy_l

    # Lodgings in remainder of West Lower range
    rem_w = y_lower_n - w_cur
    cell_w = max(5.5, round(d_west / 1.7, 2))
    min_w = max(GRAMMAR_MIN_W, round(d_west * 0.56, 2))
    if rem_w < min_w:
        if "smithy" in d.by_key:
            s_rect = list(d.by_key["smithy"]["rect"])
            s_rect[3] = y_lower_n
            d.by_key["smithy"]["rect"] = [round(v, 3) for v in s_rect]
    else:
        n_w_cells = max(1, int(round(rem_w / cell_w)))
        if n_w_cells * min_w > rem_w:
            n_w_cells = int(rem_w // min_w)
        w_spans = slice_run((w_cur, y_lower_n), [cell_w] * n_w_cells, min_w)
        if w_spans:
            for i, (u0, u1) in enumerate(w_spans):
                k = f"lower_w_cell_{i}"
                d.room(k, f"Retainers' Lodging {i + 1}", 0,
                       side_lw_w.rect(u0, u1, 0.0, d_west), "lodging", "court")
                d.door(k, "courtyard")

    # East Side Range: Chapel Block (>= 80 m^2, tall), Vestry, Laundry, Retainers' Lodgings
    side_lw_e = _Side("LW_E", False, x_e + d_east, -1.0, d_east, y_lower_s, y_lower_n)
    chapel_l = max(10.5, round(81.0 / d_east + 0.5, 1))
    chapel_rect = side_lw_e.rect(y_lower_s, y_lower_s + chapel_l, 0.0, d_east)
    d.room("chapel", "Chapel", 0, chapel_rect, "chapel", "court", fancy=2)
    d.door("chapel", "courtyard")

    e_cur = round(y_lower_s + chapel_l, 3)
    vestry_l = 3.5
    d.room("vestry", "Vestry", 0, side_lw_e.rect(e_cur, round(e_cur + vestry_l, 3), 0.0, d_east), "oratory", "outer")
    d.door("chapel", "vestry")
    e_cur = round(e_cur + vestry_l, 3)

    laundry_l = 4.0
    d.room("laundry", "Laundry", 0, side_lw_e.rect(e_cur, round(e_cur + laundry_l, 3), 0.0, d_east), "laundry", "court")
    d.door("laundry", "courtyard")
    e_cur = round(e_cur + laundry_l, 3)

    rem_e = y_lower_n - e_cur
    cell_e = max(5.5, round(d_east / 1.7, 2))
    min_e = max(GRAMMAR_MIN_W, round(d_east * 0.56, 2))
    if rem_e < min_e:
        if "laundry" in d.by_key:
            l_rect = list(d.by_key["laundry"]["rect"])
            l_rect[3] = y_lower_n
            d.by_key["laundry"]["rect"] = [round(v, 3) for v in l_rect]
    else:
        n_e_cells = max(1, int(round(rem_e / cell_e)))
        if n_e_cells * min_e > rem_e:
            n_e_cells = int(rem_e // min_e)
        e_spans = slice_run((e_cur, y_lower_n), [cell_e] * n_e_cells, min_e)
        if e_spans:
            for i, (u0, u1) in enumerate(e_spans):
                k = f"lower_e_cell_{i}"
                d.room(k, f"Retainers' Lodging E{i + 1}", 0,
                       side_lw_e.rect(u0, u1, 0.0, d_east), "lodging", "court")
                d.door(k, "courtyard")

    # --- Z 0: CROSS-RANGE 1 (Middle Gate) ------------------------------------
    mid_gate_rect = (round(x_mid - gw2, 3), y_cross1_s, round(x_mid + gw2, 3), y_cross1_n)
    d.room("mid_gate", "Middle Gate", 0, mid_gate_rect, "mural_passage", "none")
    d.door("mid_gate", "courtyard")
    d.door("mid_gate", "middle_ward")

    cr1_w_rect = (x_w, y_cross1_s, round(x_mid - gw2, 3), y_cross1_n)
    d.room("cr1_west_store", "Lower Guard Store", 0, cr1_w_rect, "guard_room", "court")
    d.door("cr1_west_store", "courtyard")
    _door_to_tower("cr1_west_store", "stair_mw_w_0", 0)

    cr1_e_rect = (round(x_mid + gw2, 3), y_cross1_s, x_e, y_cross1_n)
    d.room("cr1_east_store", "Middle Ward Store", 0, cr1_e_rect, "undercroft", "court")
    d.door("cr1_east_store", "courtyard")
    _door_to_tower("cr1_east_store", "stair_mw_e_0", 0)

    # --- Z 0: MIDDLE WARD & KEEP BLOCK ---------------------------------------
    # Keep Block: ALWAYS round (massing is a cyl)
    stair_k_w = 3.5
    apothem_k = round(keep_size / 2.0, 3)
    cy_k = round((y_mw_s + y_mw_n) / 2.0, 3)
    if keep_side == "W":
        stair_keep_rect = (round(x_w - stair_k_w, 3), round(cy_k - stair_k_w / 2.0, 3),
                           x_w, round(cy_k + stair_k_w / 2.0, 3))
        cx_k = round((x_w - stair_k_w) - apothem_k, 3)

        # East range of Middle Ward (opposite the keep)
        side_mw_opp = _Side("MW_E", False, x_e + d_east, -1.0, d_east, y_mw_s, y_mw_n)
        d.room("mw_opp_0", "Officer Quarters", 0, side_mw_opp.rect(y_mw_s, y_mw_s + l_mid / 2.0, 0.0, d_east),
               "lodging", "court")
        d.door("mw_opp_0", "middle_ward")
        _door_to_tower("mw_opp_0", "stair_mw_e_0", 0)

        d.room("mw_opp_1", "Steward's Office", 0, side_mw_opp.rect(y_mw_s + l_mid / 2.0, y_mw_n, 0.0, d_east),
               "steward_room", "court")
        d.door("mw_opp_1", "middle_ward")
    else:
        stair_keep_rect = (x_e, round(cy_k - stair_k_w / 2.0, 3),
                           round(x_e + stair_k_w, 3), round(cy_k + stair_k_w / 2.0, 3))
        cx_k = round((x_e + stair_k_w) + apothem_k, 3)

        # West range of Middle Ward (opposite the keep)
        side_mw_opp = _Side("MW_W", False, x_w - d_west, 1.0, d_west, y_mw_s, y_mw_n)
        d.room("mw_opp_0", "Officer Quarters", 0, side_mw_opp.rect(y_mw_s, y_mw_s + l_mid / 2.0, 0.0, d_west),
               "lodging", "court")
        d.door("mw_opp_0", "middle_ward")
        _door_to_tower("mw_opp_0", "stair_mw_w_0", 0)

        d.room("mw_opp_1", "Steward's Office", 0, side_mw_opp.rect(y_mw_s + l_mid / 2.0, y_mw_n, 0.0, d_west),
               "steward_room", "court")
        d.door("mw_opp_1", "middle_ward")

    poly_k, rect_k = round_tower(cx_k, cy_k, apothem_k)
    keep_rect = (round(cx_k - apothem_k, 3), round(cy_k - apothem_k, 3),
                 round(cx_k + apothem_k, 3), round(cy_k + apothem_k, 3))

    # Keep z0 rooms:
    d.room("stair_keep_0", "Keep Stair", 0, stair_keep_rect, "stairs", "none")
    d.door("stair_keep_0", "middle_ward")
    r_guard = d.room("keep_guard", "Keep Guard Chamber", 0, rect_k, "guard_room", "court", privacy=2)
    r_guard["poly"] = poly_k
    d.door("keep_guard", "stair_keep_0")

    # --- Z 0: CROSS-RANGE 2 (Upper Gate) ------------------------------------
    upper_gate_rect = (round(x_mid - gw2, 3), y_cross2_s, round(x_mid + gw2, 3), y_cross2_n)
    d.room("upper_gate", "Upper Gate", 0, upper_gate_rect, "mural_passage", "none")
    d.door("upper_gate", "middle_ward")
    d.door("upper_gate", "upper_ward")

    cr2_w_rect = (x_w, y_cross2_s, round(x_mid - gw2, 3), y_cross2_n)
    d.room("cr2_west_lodge", "Upper Guard Chamber", 0, cr2_w_rect, "guard_room", "court")
    d.door("cr2_west_lodge", "middle_ward")

    cr2_e_rect = (round(x_mid + gw2, 3), y_cross2_s, x_e, y_cross2_n)
    d.room("cr2_east_lodge", "State Attendants' Room", 0, cr2_e_rect, "antechamber", "court")
    d.door("cr2_east_lodge", "middle_ward")

    # --- Z 0: UPPER WARD SIDE RANGES & KITCHEN ------------------------------
    side_uw_w = _Side("UW_W", False, x_w - d_west, 1.0, d_west, y_upper_s, y_upper_n)
    side_uw_e = _Side("UW_E", False, x_e + d_east, -1.0, d_east, y_upper_s, y_upper_n)

    servery_l = 4.8
    servery_rect = (round(x_w - d_west, 3), round(y_upper_n - servery_l, 3), x_w, y_upper_n)
    d.room("servery", "Servery", 0, servery_rect, "servery", "court")
    d.door("servery", "upper_ward")
    _door_to_tower("servery", "stair_nw_0", 0)

    # West Upper Range (below servery)
    rem_uw_w = (y_upper_n - servery_l) - y_upper_s
    cell_uw_w = max(5.5, round(d_west / 1.7, 2))
    min_uw_w = max(GRAMMAR_MIN_W, round(d_west * 0.56, 2))
    n_uw_w = max(1, int(round(rem_uw_w / cell_uw_w)))
    if n_uw_w * min_uw_w > rem_uw_w:
        n_uw_w = int(rem_uw_w // min_uw_w)
    w_uw_spans = slice_run((y_upper_s, round(y_upper_n - servery_l, 3)), [cell_uw_w] * n_uw_w, min_uw_w)
    if w_uw_spans:
        for i, (u0, u1) in enumerate(w_uw_spans):
            k = f"upper_w_cell_{i}"
            d.room(k, f"Upper Retainer Lodging {i + 1}", 0,
                   side_uw_w.rect(u0, u1, 0.0, d_west), "lodging", "court")
            d.door(k, "upper_ward")

    # East Upper Range
    rem_uw_e = y_upper_n - y_upper_s
    cell_uw_e = max(5.5, round(d_east / 1.7, 2))
    min_uw_e = max(GRAMMAR_MIN_W, round(d_east * 0.56, 2))
    n_uw_e = max(1, int(round(rem_uw_e / cell_uw_e)))
    if n_uw_e * min_uw_e > rem_uw_e:
        n_uw_e = int(rem_uw_e // min_uw_e)
    e_uw_spans = slice_run((y_upper_s, y_upper_n), [cell_uw_e] * n_uw_e, min_uw_e)
    if e_uw_spans:
        for i, (u0, u1) in enumerate(e_uw_spans):
            k = f"upper_e_cell_{i}"
            d.room(k, f"State Lodging {i + 1}", 0,
                   side_uw_e.rect(u0, u1, 0.0, d_east), "lodging", "court")
            d.door(k, "upper_ward")

    # Kitchen Court rooms around Service Court at z0
    # 1. East range of KC: Kitchen abuts servery
    d.room("kitchen", "Kitchen", 0,
           (kc_x_court_e, kc_y_court_s, kc_x_east, y_upper_n),
           "kitchen", "court")
    d.door("kitchen", "servery")
    d.door("kitchen", "service_court")

    # 2. North range of KC: Larder, Counting House
    kc_n_spans = slice_run((kc_x_west, kc_x_court_e), [4.5, 4.5], SMALL_MIN_W)
    if kc_n_spans is None:
        mid = round((kc_x_west + kc_x_court_e) / 2.0, 3)
        kc_n_spans = [(kc_x_west, mid), (mid, kc_x_court_e)]

    d.room("larder", "Larder", 0,
           (kc_n_spans[0][0], kc_y_court_n, kc_n_spans[0][1], kc_y_north),
           "larder", "court")
    d.door("larder", "service_court")

    d.room("counting", "Counting House", 0,
           (kc_n_spans[1][0], kc_y_court_n, kc_n_spans[1][1], kc_y_north),
           "counting", "court")
    d.door("counting", "service_court")

    # 3. West range of KC: Still Room & Dairy
    kc_w_mid = round((kc_y_court_s + kc_y_court_n) / 2.0, 3)
    d.room("still_room", "Still Room", 0,
           (kc_x_west, kc_y_court_s, kc_x_court_w, kc_w_mid),
           "still_room", "court")
    d.door("still_room", "service_court")

    d.room("dairy", "Dairy", 0,
           (kc_x_west, kc_w_mid, kc_x_court_w, kc_y_court_n),
           "dairy", "court")
    d.door("dairy", "service_court")

    # 4. South range of KC: Bakehouse, Brewhouse & Servants' Hall
    kc_s_spans = slice_run((kc_x_west, kc_x_east), [6.0, 6.0, 6.0], SMALL_MIN_W)
    if kc_s_spans is None:
        s_step = (kc_x_east - kc_x_west) / 3.0
        kc_s_spans = [(round(kc_x_west + i * s_step, 3), round(kc_x_west + (i + 1) * s_step, 3)) for i in range(3)]
        kc_s_spans[-1] = (kc_s_spans[-1][0], kc_x_east)

    d.room("bakehouse", "Bakehouse", 0,
           (kc_s_spans[0][0], kc_y_south, kc_s_spans[0][1], kc_y_court_s),
           "bakehouse", "court")
    d.door("bakehouse", "service_court")

    d.room("brewhouse", "Brewhouse", 0,
           (kc_s_spans[1][0], kc_y_south, kc_s_spans[1][1], kc_y_court_s),
           "brewhouse", "court")
    d.door("brewhouse", "service_court")

    d.room("servants_hall", "Servants' Hall", 0,
           (kc_s_spans[2][0], kc_y_south, kc_s_spans[2][1], kc_y_court_s),
           "servants_hall", "court")
    d.door("servants_hall", "service_court")

    # --- Z 0: HALL RANGE -----------------------------------------------------
    # Low end (west): Buttery & Pantry flank screens passage
    y_mid_hall = round((y_upper_n + y_hall_n) / 2.0, 3)
    x_screens_w = round(x_w + w_serv, 3)
    x_screens_e = round(x_screens_w + screens_w, 3)

    buttery_rect = (x_w, y_upper_n, x_screens_w, y_mid_hall)
    d.room("buttery", "Buttery", 0, buttery_rect, "buttery", "court")
    d.door("buttery", "upper_ward")

    pantry_rect = (x_w, y_mid_hall, x_screens_w, y_hall_n)
    d.room("pantry", "Pantry", 0, pantry_rect, "pantry", "outer")
    _door_to_tower("pantry", "stair_nw_0", 0)

    screens_rect = (x_screens_w, y_upper_n, x_screens_e, y_hall_n)
    d.room("screens", "Screens Passage", 0, screens_rect, "mural_passage", "none")
    d.door("screens", "upper_ward")
    d.door("screens", "buttery")
    d.door("screens", "pantry")

    hall_rect = (x_screens_e, y_upper_n, x_e, y_hall_n)
    d.room("great_hall", "Great Hall", 0, hall_rect, "great_hall", "court", fancy=3)
    d.door("great_hall", "screens")
    d.door("great_hall", "upper_ward")
    _door_to_tower("great_hall", "stair_ne_0", 0)

    # --- Z -1: UNDERCROFT & WINE CELLAR --------------------------------------
    make_stair("stair_nw_-1", "Northwest Tower Stair", -1, "NW")
    d.stairs.append(["stair_nw_-1", "stair_nw_0"])

    wine_w = 6.5
    undercroft_rect = (x_w, y_upper_n, round(x_e - wine_w, 3), y_hall_n)
    d.room("undercroft", "Undercroft", -1, undercroft_rect, "undercroft", "none")
    d.door("stair_nw_-1", "undercroft")

    # the wine cellar and a store share the bay at the undercroft's end
    x_store = round(x_e - wine_w / 2.0, 3)
    wine_rect = (round(x_e - wine_w, 3), y_upper_n, x_store, y_hall_n)
    d.room("wine_cellar", "Wine Cellar", -1, wine_rect, "wine_cellar", "none")
    d.door("undercroft", "wine_cellar", locked=True, dc=14, kind="gate")

    d.room("cellar_store", "The Cellar Store", -1, (x_store, y_upper_n, x_e, y_hall_n),
           "undercroft", "none")
    d.door("wine_cellar", "cellar_store")

    # --- Z 1: UPPER STOREY ---------------------------------------------------
    # Stack the 6 main stair towers
    make_stair("stair_sw_1", "Southwest Tower Stair", 1, "SW")
    make_stair("stair_se_1", "Southeast Tower Stair", 1, "SE")
    make_stair("stair_mw_w_1", "Middle West Tower Stair", 1, "MW_W")
    make_stair("stair_mw_e_1", "Middle East Tower Stair", 1, "MW_E")
    make_stair("stair_nw_1", "Northwest Tower Stair", 1, "NW")
    make_stair("stair_ne_1", "Northeast Tower Stair", 1, "NE")

    d.stairs.append(["stair_sw_0", "stair_sw_1"])
    d.stairs.append(["stair_se_0", "stair_se_1"])
    d.stairs.append(["stair_mw_w_0", "stair_mw_w_1"])
    d.stairs.append(["stair_mw_e_0", "stair_mw_e_1"])
    d.stairs.append(["stair_nw_0", "stair_nw_1"])
    d.stairs.append(["stair_ne_0", "stair_ne_1"])

    # 1. Lower Ward Galleries & Chambers at z 1
    g_lw_s_rect = (x_w, round(d_gate - GALLERY_DEPTH, 3), x_e, d_gate)
    d.room("gal_lower_s1", "Lower South Gallery", 1, g_lw_s_rect, "mural_passage", "court")
    deal_chambers(1, _Side("S_gate", True, 0.0, 1.0, d_gate, x_w, x_e),
                  x_w, x_e, 0.0, d_gate - GALLERY_DEPTH, "gate1_", queue_all, "gal_lower_s1")
    _door_to_tower("gal_lower_s1", "stair_sw_1", 1)
    _door_to_tower("gal_lower_s1", "stair_se_1", 1)

    g_lw_w_rect = (round(x_w - GALLERY_DEPTH, 3), y_lower_s, x_w, y_lower_n)
    d.room("gal_lower_w1", "Lower West Gallery", 1, g_lw_w_rect, "mural_passage", "court")
    deal_chambers(1, side_lw_w, y_lower_s, y_lower_n, 0.0, d_west - GALLERY_DEPTH,
                  "w_lw1_", queue_all, "gal_lower_w1")
    _door_to_tower("gal_lower_w1", "stair_sw_1", 1)
    _door_to_tower("gal_lower_w1", "stair_mw_w_1", 1)

    g_lw_e_rect = (x_e, y_lower_s, round(x_e + GALLERY_DEPTH, 3), y_lower_n)
    d.room("gal_lower_e1", "Lower East Gallery", 1, g_lw_e_rect, "mural_passage", "court")
    deal_chambers(1, side_lw_e, y_lower_s, y_lower_n, 0.0, d_east - GALLERY_DEPTH,
                  "e_lw1_", queue_all, "gal_lower_e1")
    _door_to_tower("gal_lower_e1", "stair_se_1", 1)
    _door_to_tower("gal_lower_e1", "stair_mw_e_1", 1)

    # 2. Cross-Range 1 at z 1: Gallery link and Guest Chambers
    g_cr1_rect = (x_w, round(y_cross1_n - GALLERY_DEPTH, 3), x_e, y_cross1_n)
    d.room("gal_cross1", "Middle Ward South Gallery", 1, g_cr1_rect, "mural_passage", "court")
    deal_chambers(1, _Side("CR1_N", True, y_cross1_s, 1.0, d_cross1 - GALLERY_DEPTH, x_w, x_e),
                  x_w, x_e, 0.0, d_cross1 - GALLERY_DEPTH, "cr1_g1_", queue_all, "gal_cross1")
    _door_to_tower("gal_cross1", "stair_mw_w_1", 1)
    _door_to_tower("gal_cross1", "stair_mw_e_1", 1)

    # 3. Middle Ward Keep at z 1: Solar
    d.room("stair_keep_1", "Keep Stair", 1, stair_keep_rect, "stairs", "none")
    d.stairs.append(["stair_keep_0", "stair_keep_1"])

    solar_title = f"{lord_name}'s Solar" if lord_name else "Solar"
    lord_beds = [tuple(b) for b in lord_req["beds"]] if lord_req else [("Lord's Bed", 1)]
    lord_owners = list(lord_req["owners"]) if lord_req else []

    r_solar = d.room("solar", solar_title, 1, rect_k, "family_chamber", "outer",
                     beds=lord_beds, owners=lord_owners, cradles=lord_cradles,
                     privacy=3, fancy=3)
    r_solar["poly"] = poly_k
    d.door("solar", "stair_keep_1")

    # Middle Ward Opposite side range at z 1
    if keep_side == "W":
        g_mw_opp_rect = (x_e, y_mw_s, round(x_e + GALLERY_DEPTH, 3), y_mw_n)
        d.room("gal_mw_opp1", "Middle Ward East Gallery", 1, g_mw_opp_rect, "mural_passage", "court")
        deal_chambers(1, side_mw_opp, y_mw_s, y_mw_n, 0.0, d_east - GALLERY_DEPTH,
                      "mw_e1_", queue_all, "gal_mw_opp1")
        _door_to_tower("gal_mw_opp1", "stair_mw_e_1", 1)
    else:
        g_mw_opp_rect = (round(x_w - GALLERY_DEPTH, 3), y_mw_s, x_w, y_mw_n)
        d.room("gal_mw_opp1", "Middle Ward West Gallery", 1, g_mw_opp_rect, "mural_passage", "court")
        deal_chambers(1, side_mw_opp, y_mw_s, y_mw_n, 0.0, d_west - GALLERY_DEPTH,
                      "mw_w1_", queue_all, "gal_mw_opp1")
        _door_to_tower("gal_mw_opp1", "stair_mw_w_1", 1)

    # 4. Cross-Range 2 at z 1: Council Hall, War Room, Guest Chambers
    g_mid_w_rect = (round(x_w - GALLERY_DEPTH, 3), y_cross2_s, x_w, y_cross2_n)
    d.room("gal_west_mid1", "West Gallery Link", 1, g_mid_w_rect, "mural_passage", "none")

    g_mid_e_rect = (x_e, y_cross2_s, round(x_e + GALLERY_DEPTH, 3), y_cross2_n)
    d.room("gal_east_mid1", "East Gallery Link", 1, g_mid_e_rect, "mural_passage", "none")

    council_rect = (x_w, y_cross2_s, x_mid, y_cross2_n)
    d.room("council", "The Council Hall", 1, council_rect, "council", "outer", fancy=3)
    d.door("council", "gal_west_mid1")

    war_room_rect = (x_mid, y_cross2_s, x_e, y_cross2_n)
    d.room("war_room", "War Room", 1, war_room_rect, "war_room", "outer", fancy=2)
    d.door("war_room", "gal_east_mid1")
    d.door("council", "war_room")

    # 5. Upper Ward at z 1: State Suite, Long Gallery, North Gallery
    # State Suite on state_side, Long Gallery on lg_side
    if state_side == "W":
        # West side has State Suite
        g_state_rect = (round(x_w - GALLERY_DEPTH, 3), y_upper_s, x_w, y_upper_n)
        d.room("gal_state1", "State Gallery", 1, g_state_rect, "mural_passage", "court")
        d.door("gal_state1", "gal_west_mid1")

        state_u_spans = slice_run((y_upper_s, y_upper_n), [5.5, 7.0, 6.5, 7.0], GRAMMAR_MIN_W)
        if state_u_spans is None:
            l4 = l_upper / 4.0
            state_u_spans = [(round(y_upper_s + i * l4, 3), round(y_upper_s + (i + 1) * l4, 3)) for i in range(4)]
            state_u_spans[-1] = (state_u_spans[-1][0], round(y_upper_n, 3))

        # 1. Guard Chamber (antechamber)
        r0 = side_uw_w.rect(state_u_spans[0][0], state_u_spans[0][1], 0.0, d_west - GALLERY_DEPTH)
        d.room("guard_chamber", "Guard Chamber", 1, r0, "antechamber", "outer", fancy=1)
        d.door("gal_state1", "guard_chamber")

        # 2. Presence Chamber (state_chamber)
        r1 = side_uw_w.rect(state_u_spans[1][0], state_u_spans[1][1], 0.0, d_west - GALLERY_DEPTH)
        d.room("presence_chamber", "Presence Chamber", 1, r1, "state_chamber", "outer", fancy=2)
        d.door("gal_state1", "presence_chamber")
        d.door("guard_chamber", "presence_chamber")

        # 3. Audience Chamber (state_chamber)
        r2 = side_uw_w.rect(state_u_spans[2][0], state_u_spans[2][1], 0.0, d_west - GALLERY_DEPTH)
        d.room("audience_chamber", "Audience Chamber", 1, r2, "state_chamber", "outer", fancy=2)
        d.door("gal_state1", "audience_chamber")
        d.door("presence_chamber", "audience_chamber")

        # 4. Throne Room (state_chamber)
        r3 = side_uw_w.rect(state_u_spans[3][0], state_u_spans[3][1], 0.0, d_west - GALLERY_DEPTH)
        d.room("throne_room", "Throne Room", 1, r3, "state_chamber", "outer", fancy=3)
        d.door("gal_state1", "throne_room")
        d.door("audience_chamber", "throne_room")
        _door_to_tower("gal_state1", "stair_nw_1", 1)

        # East side has Long Gallery
        lg_rect = (x_e, y_upper_s, round(x_e + LONG_GALLERY_DEPTH, 3), y_upper_n)
        d.room("long_gallery", "Long Gallery", 1, lg_rect, "long_gallery", "court", fancy=3)
        d.door("long_gallery", "gal_east_mid1")
        _door_to_tower("long_gallery", "stair_ne_1", 1)

        # Behind Long Gallery: Library, Withdrawing Chamber, Study
        lg_back_w = d_east - LONG_GALLERY_DEPTH
        side_uw_e_back = _Side("UW_E_back", False, x_e + d_east, -1.0, lg_back_w, y_upper_s, y_upper_n)
        max_lg_room_l = round(lg_back_w / 0.56, 1)
        lib_l = min(max_lg_room_l, min(9.0, l_upper * 0.4))
        withdr_l = min(max_lg_room_l, min(8.0, l_upper * 0.35))
        rem_l = l_upper - lib_l - withdr_l
        if rem_l < GRAMMAR_MIN_W:
            give = min(rem_l, max(0.0, max_lg_room_l - withdr_l))
            withdr_l += give
            rem_l -= give
            if rem_l > 0.0:
                give2 = min(rem_l, max(0.0, max_lg_room_l - lib_l))
                lib_l += give2
                rem_l -= give2

        d.room("library", "Library", 1, side_uw_e_back.rect(y_upper_s, y_upper_s + lib_l, 0.0, lg_back_w),
               "library", "outer", fancy=2)
        d.door("long_gallery", "library")

        d.room("withdrawing", "Withdrawing Chamber", 1,
               side_uw_e_back.rect(y_upper_s + lib_l, y_upper_s + lib_l + withdr_l, 0.0, lg_back_w),
               "withdrawing_chamber", "outer", fancy=2)
        d.door("long_gallery", "withdrawing")

        if rem_l >= GRAMMAR_MIN_W:
            deal_chambers(1, side_uw_e_back, y_upper_s + lib_l + withdr_l, y_upper_n,
                          0.0, lg_back_w, "lg_ch1_", queue_all, "long_gallery")
    else:
        # East side has State Suite
        g_state_rect = (x_e, y_upper_s, round(x_e + GALLERY_DEPTH, 3), y_upper_n)
        d.room("gal_state1", "State Gallery", 1, g_state_rect, "mural_passage", "court")
        d.door("gal_state1", "gal_east_mid1")

        state_u_spans = slice_run((y_upper_s, y_upper_n), [5.5, 7.0, 6.5, 7.0], GRAMMAR_MIN_W)
        if state_u_spans is None:
            l4 = l_upper / 4.0
            state_u_spans = [(round(y_upper_s + i * l4, 3), round(y_upper_s + (i + 1) * l4, 3)) for i in range(4)]
            state_u_spans[-1] = (state_u_spans[-1][0], round(y_upper_n, 3))

        # 1. Guard Chamber
        r0 = side_uw_e.rect(state_u_spans[0][0], state_u_spans[0][1], 0.0, d_east - GALLERY_DEPTH)
        d.room("guard_chamber", "Guard Chamber", 1, r0, "antechamber", "outer", fancy=1)
        d.door("gal_state1", "guard_chamber")

        # 2. Presence Chamber
        r1 = side_uw_e.rect(state_u_spans[1][0], state_u_spans[1][1], 0.0, d_east - GALLERY_DEPTH)
        d.room("presence_chamber", "Presence Chamber", 1, r1, "state_chamber", "outer", fancy=2)
        d.door("gal_state1", "presence_chamber")
        d.door("guard_chamber", "presence_chamber")

        # 3. Audience Chamber
        r2 = side_uw_e.rect(state_u_spans[2][0], state_u_spans[2][1], 0.0, d_east - GALLERY_DEPTH)
        d.room("audience_chamber", "Audience Chamber", 1, r2, "state_chamber", "outer", fancy=2)
        d.door("gal_state1", "audience_chamber")
        d.door("presence_chamber", "audience_chamber")

        # 4. Throne Room
        r3 = side_uw_e.rect(state_u_spans[3][0], state_u_spans[3][1], 0.0, d_east - GALLERY_DEPTH)
        d.room("throne_room", "Throne Room", 1, r3, "state_chamber", "outer", fancy=3)
        d.door("gal_state1", "throne_room")
        d.door("audience_chamber", "throne_room")
        _door_to_tower("gal_state1", "stair_ne_1", 1)

        # West side has Long Gallery
        lg_rect = (round(x_w - LONG_GALLERY_DEPTH, 3), y_upper_s, x_w, y_upper_n)
        d.room("long_gallery", "Long Gallery", 1, lg_rect, "long_gallery", "court", fancy=3)
        d.door("long_gallery", "gal_west_mid1")
        _door_to_tower("long_gallery", "stair_nw_1", 1)

        # Behind Long Gallery: Library, Withdrawing Chamber
        lg_back_w = d_west - LONG_GALLERY_DEPTH
        side_uw_w_back = _Side("UW_W_back", False, x_w - d_west, 1.0, lg_back_w, y_upper_s, y_upper_n)
        max_lg_room_l = round(lg_back_w / 0.56, 1)
        lib_l = min(max_lg_room_l, min(9.0, l_upper * 0.4))
        withdr_l = min(max_lg_room_l, min(8.0, l_upper * 0.35))
        rem_l = l_upper - lib_l - withdr_l
        if rem_l < GRAMMAR_MIN_W:
            give = min(rem_l, max(0.0, max_lg_room_l - withdr_l))
            withdr_l += give
            rem_l -= give
            if rem_l > 0.0:
                give2 = min(rem_l, max(0.0, max_lg_room_l - lib_l))
                lib_l += give2
                rem_l -= give2

        d.room("library", "Library", 1, side_uw_w_back.rect(y_upper_s, y_upper_s + lib_l, 0.0, lg_back_w),
               "library", "outer", fancy=2)
        d.door("long_gallery", "library")

        d.room("withdrawing", "Withdrawing Chamber", 1,
               side_uw_w_back.rect(y_upper_s + lib_l, y_upper_s + lib_l + withdr_l, 0.0, lg_back_w),
               "withdrawing_chamber", "outer", fancy=2)
        d.door("long_gallery", "withdrawing")

        if rem_l >= GRAMMAR_MIN_W:
            deal_chambers(1, side_uw_w_back, y_upper_s + lib_l + withdr_l, y_upper_n,
                          0.0, lg_back_w, "lg_ch1_", queue_all, "long_gallery")

    # Hall Range on z 1: North Gallery & Family Chambers
    g_north_rect = (x_w, y_upper_n, x_e, round(y_upper_n + GALLERY_DEPTH, 3))
    d.room("gal_north1", "North Gallery", 1, g_north_rect, "mural_passage", "court")
    deal_chambers(1, _Side("N_hall", True, y_hall_n, -1.0, d_hall - GALLERY_DEPTH, x_w, x_e),
                  x_w, x_e, 0.0, d_hall - GALLERY_DEPTH, "hall1_", queue_all, "gal_north1")
    _door_to_tower("gal_north1", "stair_nw_1", 1)
    _door_to_tower("gal_north1", "stair_ne_1", 1)

    # 6. Servant Dormitories on z 1 over the Kitchen Court
    req0 = dorms[0]
    nm0 = _chamber_name(req0, names, themes, theme_i) or req0.get("label") or "Servants' Dormitory"
    for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
        if word.lower() in nm0.lower():
            nm0 = nm0.replace(word, "Chamber")
    dorm1_rect = (kc_x_court_e, round(y_upper_n - servery_l, 3), kc_x_east, kc_y_north)
    d.room("servant_dorm_1", nm0, 1, dorm1_rect, "servant_dorm", "outer",
           beds=[tuple(b) for b in req0["beds"]], owners=req0["owners"],
           reserved=(not req0["owners"]), privacy=1)
    d_dorm = d.by_key["servant_dorm_1"]
    for r in d.rooms:
        if r["z"] == 1 and r["key"] != "servant_dorm_1" and not r["kind"].endswith("court") and r["kind"] != "courtyard":
            pt = G.shared_segment_point(d_dorm, r, min_span=0.9) if (G.has_shape(d_dorm) or G.has_shape(r)) else G.door_point(d_dorm["rect"], r["rect"], min_span=0.9)
            if pt:
                d.door("servant_dorm_1", r["key"])
                break

    if len(dorms) > 1:
        rest_dorms = dorms[1:]
        pref_w = CHAMBER_PREF_W["servant_dorm"]
        min_w = GRAMMAR_MIN_W
        wants = [pref_w] * len(rest_dorms)
        spans = slice_run((kc_x_west, kc_x_court_e), wants, min_w)
        if spans is None:
            spans = slice_run((kc_x_west, kc_x_court_e), [min_w] * len(rest_dorms), min_w)
        if spans:
            prev_k = "servant_dorm_1"
            for j in range(len(spans) - 1, -1, -1):
                req = rest_dorms[j]
                u0, u1 = spans[j]
                k = f"servant_dorm_{j + 2}"
                nm = _chamber_name(req, names, themes, theme_i) or req.get("label") or "Maids' Dormitory"
                for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
                    if word.lower() in nm.lower():
                        nm = nm.replace(word, "Chamber")
                d.room(k, nm, 1, (u0, kc_y_court_n, u1, kc_y_north),
                       "servant_dorm", "outer", beds=[tuple(b) for b in req["beds"]],
                       owners=req["owners"], reserved=(not req["owners"]), privacy=1)
                d.door(prev_k, k)
                prev_k = k

    # --- KEEP STOREY 2 (z = 2): Great Chamber --------------------------------
    d.room("stair_keep_2", "Keep Stair", 2, stair_keep_rect, "stairs", "none")
    d.stairs.append(["stair_keep_1", "stair_keep_2"])
    r_gc = d.room("great_chamber", "Great Chamber", 2, rect_k, "great_chamber", "outer", fancy=3)
    r_gc["poly"] = poly_k
    d.door("great_chamber", "stair_keep_2")

    # --- KEEP STOREY 3 (z = 3): Nursery/Oratory ------------------------------
    d.room("stair_keep_3", "Keep Stair", 3, stair_keep_rect, "stairs", "none")
    d.stairs.append(["stair_keep_2", "stair_keep_3"])

    waives = ["wardrobe", "garderobe"]
    total_cradles = sum(int(r.get("cradles", 0) or 0) for r in manifest.get("requirements", []))
    if total_cradles > 0:
        for _rm in d.rooms:
            _rm["cradles"] = 0
        r_top = d.room("nursery", "Royal Nursery", 3, rect_k, "nursery", "outer",
                       beds=[("Bed", 2), ("Cot", 2), ("Trundle Bed", 1)],
                       cradles=total_cradles, fancy=2)
        r_top["poly"] = poly_k
        d.door("nursery", "stair_keep_3")
    else:
        r_top = d.room("oratory", "The King's Oratory", 3, rect_k, "oratory", "outer", fancy=2)
        r_top["poly"] = poly_k
        d.door("oratory", "stair_keep_3")
        waives.append("nursery")

    # --- STOREY 2 (z = 2) FOR RANGES: BATTLEMENTS OR UPPER CHAMBERS ----------
    if s_pref == 2:
        # South Walk over gate range at z 2 from SE stair tower
        make_stair("stair_se_2", "Southeast Tower Stair", 2, "SE")
        d.stairs.append(["stair_se_1", "stair_se_2"])
        walk_rect = (x_w, 0.0, x_e, d_gate)
        d.room("south_walk", "South Walk", 2, walk_rect, "battlements", "none")
        d.door("south_walk", "stair_se_2")
    else:
        # At s_pref 3: Upper chamber floors on z 2
        make_stair("stair_sw_2", "Southwest Tower Stair", 2, "SW")
        make_stair("stair_se_2", "Southeast Tower Stair", 2, "SE")
        make_stair("stair_mw_w_2", "Middle West Tower Stair", 2, "MW_W")
        make_stair("stair_mw_e_2", "Middle East Tower Stair", 2, "MW_E")
        make_stair("stair_nw_2", "Northwest Tower Stair", 2, "NW")
        make_stair("stair_ne_2", "Northeast Tower Stair", 2, "NE")

        d.stairs.append(["stair_sw_1", "stair_sw_2"])
        d.stairs.append(["stair_se_1", "stair_se_2"])
        d.stairs.append(["stair_mw_w_1", "stair_mw_w_2"])
        d.stairs.append(["stair_mw_e_1", "stair_mw_e_2"])
        d.stairs.append(["stair_nw_1", "stair_nw_2"])
        d.stairs.append(["stair_ne_1", "stair_ne_2"])

        # z 2 galleries along Lower Ward ranges
        d.room("gal_lower_w2", "Upper Lower West Gallery", 2, g_lw_w_rect, "mural_passage", "court")
        deal_chambers(2, side_lw_w, y_lower_s, y_lower_n, 0.0, d_west - GALLERY_DEPTH,
                      "w_lw2_", queue_all, "gal_lower_w2")
        _door_to_tower("gal_lower_w2", "stair_sw_2", 2)
        _door_to_tower("gal_lower_w2", "stair_mw_w_2", 2)

        d.room("gal_lower_e2", "Upper Lower East Gallery", 2, g_lw_e_rect, "mural_passage", "court")
        deal_chambers(2, side_lw_e, y_lower_s, y_lower_n, 0.0, d_east - GALLERY_DEPTH,
                      "e_lw2_", queue_all, "gal_lower_e2")
        _door_to_tower("gal_lower_e2", "stair_se_2", 2)
        _door_to_tower("gal_lower_e2", "stair_mw_e_2", 2)

        waives.append("battlements")

    # --- Faith & Quirks ------------------------------------------------------
    if faith_id:
        try:
            from db import religion_catalog as _cat
            nm = _cat.castle_chapel_name(faith_id)
            if nm:
                d.by_key["chapel"]["name"] = nm
        except Exception:
            pass

    if "relic_chapel" in style["quirks"]:
        grp = "christian"
        try:
            from db import religion_catalog as _cat
            grp = _cat.get(faith_id)["group"] if faith_id else "christian"
        except Exception:
            grp = "christian"
        if grp == "pagan":
            d.by_key["chapel"]["name"] = "The Idol-Hoard"
        elif "Chapel" in (d.by_key["chapel"]["name"] or ""):
            d.by_key["chapel"]["name"] = "Chapel of the Relic"
        d.by_key["chapel"]["fancy"] = 2

    # --- Pallets & Spill -----------------------------------------------------
    servants_hall_key = "servants_hall" if "servants_hall" in d.by_key else None
    for p in manifest.get("pallets", []):
        role_key = p["room_role"]
        target = role_key if role_key in d.by_key else None
        if target is None:
            if role_key in ("kitchen", "buttery", "pantry", "larder"):
                target = "kitchen"
            else:
                target = servants_hall_key or "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])

    spilled = []
    for req in queue_all:
        if req["kind"] != "guest_chamber":
            spilled.extend(req["owners"])
    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    from db.castle_plan import house_spilled_nobles
    spilled = house_spilled_nobles(d, spilled, manifest)
    if spilled:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Cot" if dorm_rooms else "Straw Pallet", len(spilled)])
        target["owner_cids"].extend(spilled)

    # --- THE DRUMS ARE ROOMS -------------------------------------------------
    # A corner drum is four or five metres across inside: the newel stair is a
    # cell to one side of it, not the whole tower (the user, 2026-09-21:
    # "these massive towers are ONLY spiral stairs now ... the towers are huge
    # in comparison to the rooms"). tower_rooms cuts every oversized stair
    # room into a 2.6 m cell that KEEPS the key -- so every stair pair and
    # every door still resolves -- and a chamber on the rest, and leaves a
    # drum alone when no cell placement keeps all its doors on a wall.
    tower_rooms.split_stair_drums(d)

    # --- Massing -------------------------------------------------------------
    top_z = max(r["z"] for r in d.rooms)
    storeys = top_z + 1
    range_h = 4.4 + 3.4 * (3 if s_pref == 3 else 2)
    tower_h = range_h + 3.2
    keep_h = 4.4 + 3.4 * 4 + 1.2
    massing = []

    def box(kind: str, rect: tuple[float, float, float, float], h: float,
            roof: str, shape: str | None = None) -> None:
        m = {
            "kind": kind,
            "x1": round(rect[0], 3),
            "y1": round(rect[1], 3),
            "x2": round(rect[2], 3),
            "y2": round(rect[3], 3),
            "h": round(h, 2),
            "roof": roof,
        }
        if shape:
            m["shape"] = shape
        massing.append(m)

    # 1. Gate Range
    box("range", (x_w, 0.0, round(x_mid - gw2, 3), d_gate), range_h, "gable")
    box("range", (round(x_mid + gw2, 3), 0.0, x_e, d_gate), range_h, "gable")
    box("gate", gate_rect, range_h + 1.8, "merlons")

    # 2. Lower Ward Side Ranges
    box("range", (round(x_w - d_west, 3), y_lower_s, x_w, y_lower_n), range_h, "gable")
    box("range", (x_e, y_lower_s, round(x_e + d_east, 3), y_lower_n), range_h, "gable")

    # 3. Cross-Range 1 (Middle Gate)
    box("range", (round(x_w - d_west, 3), y_cross1_s, round(x_mid - gw2, 3), y_cross1_n), range_h, "gable")
    box("range", (round(x_mid + gw2, 3), y_cross1_s, round(x_e + d_east, 3), y_cross1_n), range_h, "gable")
    box("gate", mid_gate_rect, range_h + 1.2, "merlons")

    # 4. Middle Ward
    # Keep Block: cylindrical tower of 4 storeys + square stair
    box("tower", keep_rect, keep_h, "merlons", "cyl")
    box("tower", stair_keep_rect, keep_h, "merlons", "box")
    # Opposite range
    if keep_side == "W":
        box("range", (x_e, y_mw_s, round(x_e + d_east, 3), y_mw_n), range_h, "gable")
    else:
        box("range", (round(x_w - d_west, 3), y_mw_s, x_w, y_mw_n), range_h, "gable")

    # 5. Cross-Range 2 (Upper Gate)
    box("range", (x_w, y_cross2_s, round(x_mid - gw2, 3), y_cross2_n), range_h, "gable")
    box("range", (round(x_mid + gw2, 3), y_cross2_s, x_e, y_cross2_n), range_h, "gable")
    box("gate", upper_gate_rect, range_h + 1.2, "merlons")

    # 6. Upper Ward Side Ranges
    box("range", (round(x_w - d_west, 3), y_upper_s, x_w, y_upper_n), range_h, "gable")
    box("range", (x_e, y_upper_s, round(x_e + d_east, 3), y_upper_n), range_h, "gable")

    # 7. Hall Range
    box("range", (x_w, y_upper_n, x_e, y_hall_n), range_h, "gable")

    # 8. Six Corner Towers
    t_shape = "cyl" if is_round else "box"
    box("tower", bbox_sw, tower_h, "merlons", t_shape)
    box("tower", bbox_se, tower_h, "merlons", t_shape)
    box("tower", bbox_mw_w, tower_h, "merlons", t_shape)
    box("tower", bbox_mw_e, tower_h, "merlons", t_shape)
    box("tower", bbox_nw, tower_h, "merlons", t_shape)
    box("tower", bbox_ne, tower_h, "merlons", t_shape)

    # 9. Kitchen Court ranges
    kc_h = 4.4 + 3.4 * 2
    box("range", (kc_x_west, kc_y_court_n, round(x_w - d_west, 3), kc_y_north), kc_h, "gable")
    box("range", (kc_x_west, kc_y_south, round(x_w - d_west, 3), kc_y_court_s), kc_h, "gable")
    box("range", (kc_x_west, kc_y_court_s, kc_x_court_w, kc_y_court_n), kc_h, "gable")
    box("range", (kc_x_court_e, kc_y_court_s, round(x_w - d_west, 3), kc_y_court_n), kc_h, "gable")

    # --- THE PIVOT: the upper block turned about the middle ward ------------
    # The line is the CROSS-RANGE'S OWN SOUTH FACE, so the cross-range turns
    # with the block it belongs to and the middle ward's court is what bends.
    pivot_deg = _pivot(d, courts, massing, seed, y_cross2_s, x_mid,
                       {"key": "middle_ward", "court_i": courts.index(court_mid_rect),
                        "x0": x_w, "x1": x_e, "y0": y_mw_s},
                       style)

    # Overall bounds
    min_x = min(r["rect"][0] for r in d.rooms)
    max_x = max(r["rect"][2] for r in d.rooms)
    min_y = min(r["rect"][1] for r in d.rooms)
    max_y = max(r["rect"][3] for r in d.rooms)
    total_w = max_x - min_x
    total_l = max_y - min_y

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": arch_tier,
        "archetype": "multi_ward",
        "storeys": storeys,
        "width": round(total_w, 3),
        "length": round(total_l, 3),
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],
        "style": style,
        "massing": massing,
        "courts": courts,
        "rooms": d.rooms,
        "doors": d.doors,
        "stairs": d.stairs,
        "entrance": {
            "room": "gate_passage",
            "x": round(x_mid, 3),
            "y": 0.0,
        },
        "_mirror": mirror,
        "_waives": sorted(waives),
    }
