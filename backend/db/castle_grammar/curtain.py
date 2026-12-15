"""The defensive curtain: a bailey thrown round a house that stands open.

The enclosure, the courtyard house, the double court and the multi-ward ARE
rings — their lodgings are the wall. The tower keep, the hall-and-tower, the
manor, the long house, the H-plan and the palace are buildings standing in
the open, and the user (2026-09-21): *"the palace, for instance, is not very
defendable currently, not like the enclosure. For the castles which don't
have enclosed keeps, I think a defensive wall on the plan would be
important."*

``wrap(plan, seed, manifest)`` takes such a plan BEFORE ``assemble.finish``
and walls it. There are THREE MODES, rolled per wrapped plan — the user
(2026-09-21), shown fifteen rectangular baileys: *"I wasn't expecting only
rectangular walls. I was hoping for some of them to integrate with the walls
of the keep itself... I just want to see variance, so that even the
archetypes end up looking unique between generations."*

===================== ===== ================================================
``free``              0.25  the old ring: the house stands in the middle of
                            a rectangle (or a chamfered one) and the wall
                            touches it nowhere
``attached_d``        0.45  the wall LEAVES THE HOUSE at two of its corners
                            and swings round a yard on ONE side as a
                            half-ellipse cut into straight segments
``attached_poly``     0.30  the same, as 3-5 jittered straight runs
===================== ===== ================================================

In the two ATTACHED modes the house's own outer wall IS one side of the
enclosure: the yard lies on the side its front door is on, and the house's
other three faces stand on the outside as the defence (they already carry
thick walls and arrow slits). The approach then runs gate -> yard -> house
door, the way Raglan's does.

HOW MUCH OF THE HOUSE THE WALL ENVELOPS is a roll of its own. The user
(2026-09-21), shown fifteen attached wards: *"on tier 1, the towers all spawn
on the bottom corners instead of the top. I'd like to see some with one or
two walls connected to the top corner of the tower."* The entrance side does
not move and the gatehouse stays on the run in front; what the ``wrap`` roll
chooses is WHICH TWO POINTS of the house outline the wall springs from, the
ring always running round the OUTSIDE between them through the front:

===================== ===== ================================================
``front``             0.35  the two south corners: the D as it was, three
                            faces of the house exposed
``front_flank``       0.30  a back corner and the opposite south corner
                            (``wrapside`` picks which flank), so the wall
                            runs from the top corner down one flank and
                            round the front: two faces exposed, an L yard
``half``              0.15  one south corner and the MIDPOINT of the
                            opposite flank, so that flank is half enclosed
                            and a drum straddles the house mid-face
``three``             0.20  both north corners: both flanks and the front,
                            only the back exposed, a U-shaped yard, and with
                            p 0.5 a 1.6 m **postern** on a back-facing run
===================== ===== ================================================

An enveloping ring is not an arc on a chord: it is the house's own bbox
padded by the yard depth on the enclosed sides, its corners chamfered (a flat
cut for ``attached_poly``, jittered, a three-point round for ``attached_d``)
and its long runs split at ``RUN_SPLIT`` so a mural drum stands halfway along
them. It is traversed COUNTER-CLOCKWISE — down the west flank, east along the
front, up the east flank — because the left normal of every edge is what the
walk, the gate and the yard all take for "inward". The yard region closes on
the HOUSE'S OWN MIDDLE rather than on a tab off the attach line, and the
house is then cut back out of it, so every enveloped strip is yard and each
ends flush against real masonry. Two enclosed sides grow the plan on both
axes, so the depth is capped (``WRAP_DEPTH_CAP``) and again against
``EXTENT_CAP``; a house too big for either keeps the front pair. A ring
house's outer ward always keeps the front pair — it hangs off its gate face
and nothing else.

THE ATTACHED WARD, in the order it is built:

* the **attach side** is the face the plan's ``entrance`` sits on. Every
  archetype lays its gate south, so in practice that is the SOUTH face; a
  plan whose door is anywhere else falls back to ``free`` (``finish``
  centres and mirrors but never rotates, so a gate on a flank would leave
  the entrance off the king's road);
* the two **attach points** are the outer corners of the house's bbox on
  that face, each pulled to the nearest real room vertex within 3 m so the
  curtain springs from masonry and not from thin air. A face too narrow to
  anchor a ward pushes them out along the face line (``MIN_CHORD``) and the
  gap between the corner and the attach point is walled as a **stub**;
* the **arc** springs from the attach points and bulges away from the house
  by a rolled yard depth of 14-30 m. ``attached_d`` cuts a half-ellipse into
  4-7 straight segments; ``attached_poly`` takes 3-5 and jitters each joint
  in angle and in reach, backing the jitter off until the bulge is convex
  again;
* a **tower on every joint, the attach points included**. There the drum
  straddles the house corner: it is the drum MINUS the house's own solid, so
  it never overlaps a room; too small a remnant tries a drum four fifths the
  size, and failing that the wall simply dies into the house wall;
* the **gatehouse** on the segment farthest from the house — the middle of
  the D — or, with p 0.35, on a side segment, so the approach turns. A
  segment long enough takes twin drums of its own; a short one is flanked by
  the joint towers that already stand at its ends. The passage is a YAWED
  room and its masonry a chain of axis boxes, because a segment of an arc is
  not axis-aligned;
* the **yard**: the ring's inside less the house, the towers and the gate.
  One ``Outer Court`` when it fits the 40 m nav cap, else two or three cut
  on STRAIGHT north-south / east-west lines — never the free ring's
  diagonal wedges, which the user read as walls;
* with p 0.30 a **second, outer ward**: a deeper D on a chord pushed 10-20 m
  past the first one's, its own gate, and the inner gate opening into it.
  Its end towers are skipped — the inner ward's already stand there. If it
  will not seat, the plan keeps the single ward rather than losing the wall.

A **ring house** (the enclosure, the courtyard house, the double court, the
multi-ward) is its own curtain already and never takes a ring of its own.
With p 0.30 it takes an ATTACHED OUTER WARD instead, hung off the face its
gate range stands on: the ward's gatehouse becomes the castle's entrance and
the old gate passage opens into the ``Outer Ward``. That is how a tier-5
enclosure grows without breaking the 40 m court cap.

The free ring, unchanged:

* a **ring** — the union bbox of the standing rooms padded by a rolled yard
  margin (deepest to the south, where the approach is), either a rectangle
  or a rectangle with one or both NORTH corners cut off at 45 degrees;
* a **curtain wall** 2.0 m thick on every ring edge: masonry (a ``massing``
  block, roof "merlons") at ground level, and a **wall walk** room on z1
  standing on top of it;
* an **octagonal mural tower** on every ring vertex, offset half a wall
  thickness inward so the wall walk dies into a whole tower face; each is cut
  into a 2.6 m stacked stair cell and a tower lodging, or is a stair turret
  when the lodging would fail the width law. A ring with no 45 degree edge
  may roll SQUARE towers instead (an octagon's faces lie every 45 degrees, so
  it is the only tower shape a chamfered ring can dock a walk against);
* a **twin-towered gatehouse** on the south wall at the house's own front
  door, so the approach is straight: a passage through the wall with a porch
  beyond it, a drum either side, and the plan's ``entrance`` moved to the
  porch's outer wall. The house's old front door becomes an ordinary door
  into the yard;
* the **yards** — the ring's interior less the house, the towers and the
  gatehouse, banded south / east / north / west and cut to the 40 m court
  nav cap. They are ``inner_court`` rooms AND entries in ``plan["courts"]``,
  which is what keeps a house wall that now faces a yard reading as a COURT
  wall (``geometry.classify_sides``) instead of losing its windows to
  "shared".

THE ROLLS. No ``rng`` draw is taken here — the archetype's stream has already
run and a draw would shift every later castle. Every choice is
``zlib.crc32(f"{seed}:curtain:{what}")``:

===================== ==========================================================
``apply``             p by archetype: tower .60, hall_tower .50, manor .40,
                      long_house .35, h_plan .50, palace .70
``margin_s``          the south yard, 7-14 m (the bailey is largest before the
                      gate)
``margin_n/e/w``      the other yards, 5-9 m
``apothem``           the tower's wall distance from centre: 3.3 / 3.6 / 3.9 /
                      4.2 m. (The brief said ~3.0-3.6; at 3.0 the lodging's
                      inscribed rect is 3.1 m and fails ``GRAMMAR_MIN_W`` 3.4,
                      so every tower degenerated to a stair turret. 3.3 is the
                      floor at which a drum splits.)
``ringshape``         p 0.5 a plain rectangle, else chamfered
``chamfer_which``     NE / NW / both
``chamfer_len``       8-14 m, capped at 0.3 of the shorter ring side
``sqtowers``          p 0.3 square towers — rectangular rings only
``gate_offset``       p 0.4 the gate leaves the house's axis
``gate_dx``           by up to a sixth of the south wall either way
===================== ==========================================================

and for the attached wards:

===================== ==========================================================
``mode``              free .25 / attached_d .45 / attached_poly .30
``wrap``              front .35 / front_flank .30 / half .15 / three .20 —
                      never for a ring house's outer ward
``wrapside``          p 0.5 the enveloped flank is the west one
``<n>wj<i><j>``       an enveloping corner point's outward jitter, +/- a
                      tenth of the depth (``attached_poly`` only)
``<n>ws<i><q>``       a split point's, +/- 0.06 of it
``<n>postern``        p 0.5 a three-sided ward has a sally port
``ward``              p 0.30 that a RING house grows an outer ward at all
``wardmode``          p 0.6 that ward is a D rather than a polygon
``second``            p 0.30 a second ward outside the first
``apothem``           reread against ``ATTACH_APOTHEMS``: 3.6-4.6 m
``w1depth``           the first ward's yard depth, 14-30 m, then capped to
                      about its own width
``w2ext``             how far the outer ward's chord runs past the inner's,
                      10-20 m; its depth is the inner's + 12-20
``cwa<n>_segs``       the segment count: 4-7 for a D, 3-5 for a polygon, and
                      counted DOWN from there until a walk fits between two
                      drums and one run will take a gatehouse
``cwa<n>_jt<i>``      the joint's angle jitter, +/- a third of a segment
``cwa<n>_jr<i>``      the joint's reach, 0.84-1.16 of the depth
``cwa<n>_sides``      p 0.5 twelve-sided drums rather than octagons
``cwa<n>_gside``      p 0.35 the gate goes on a side segment
``cwa<n>_gwhich``     which side segment
``cwa<n>_gdx``        the gate's slide along a segment with room to spare
===================== ==========================================================

The two jitters and the segment count are asked for again with one segment
fewer, and again with two, when the ward will not seat; the draw COUNT is
still zero, since every one of them is a crc of the plan seed.

Nothing in here is drawn by the sketch or the client beyond what already is:
a ``wall`` massing block is a box like any other, and ``SettlementTier``
renders the list generically.
"""
from __future__ import annotations

import copy
import math
import os
import zlib

from . import geometry as G
from . import polyrooms as P
from .strips import Strip

# --- the constants the bailey is built from ---------------------------------
WALL_T = 2.0            # curtain thickness; the wall walk is exactly this deep
STAIR_CELL = 2.6        # the stacked stair square inside a drum
GATE_W = 3.2            # the gate passage's clear width
GATE_PORCH = 3.0        # how far the porch stands proud of the curtain
COURT_CAP = 38.0        # assemble.COURT_CAP_M 40, with slack for rounding
MIN_WALK = 3.0          # a wall walk shorter than this is not worth a room
BASE_H = 4.4            # the enclosure's storey maths, so the sheets agree
STOREY_H = 3.4

CHANCE = {"tower": 0.60, "hall_tower": 0.50, "manor": 0.40,
          "long_house": 0.35, "h_plan": 0.50, "palace": 0.70}
APOTHEMS = (3.3, 3.6, 3.9, 4.2)
# An attached ward's drums are its whole accommodation — the house keeps its
# own — and 3.3 is exactly the apothem at which ``split_tower`` gives up and
# the drum becomes a bare stair turret. A ward of six stair turrets houses
# nobody, so its drums start where a lodging still fits.
ATTACH_APOTHEMS = (3.6, 3.9, 4.2, 4.6)

# --- the attached ward ------------------------------------------------------
MODE_WEIGHTS = (("free", 0.25), ("attached_d", 0.45), ("attached_poly", 0.30))
# HOW MUCH OF THE HOUSE THE WALL ENVELOPS. The user (2026-09-21), shown the
# attached wards: *"on tier 1, the towers all spawn on the bottom corners
# instead of the top. I'd like to see some with one or two walls connected to
# the top corner."* The gate and the entrance never move off the front; what
# moves is WHICH TWO POINTS of the house outline the wall springs from, the
# arc always running round the OUTSIDE between them through the front.
#   front        the two south corners, three faces exposed (as it was)
#   front_flank  a back corner and the opposite south corner: down one flank
#                and round the front, two faces exposed, an L-shaped yard
#   half         one south corner and the MIDPOINT of the opposite flank, so
#                one flank is half enclosed and a drum straddles it mid-face
#   three        both north corners: both flanks and the front, only the back
#                exposed, a U-shaped yard
WRAP_WEIGHTS = (("front", 0.35), ("front_flank", 0.30), ("half", 0.15), ("three", 0.20))
WRAP_DEPTH_CAP = {"front_flank": 26.0, "half": 26.0, "three": 22.0}
WRAP_MIN_DEPTH = 8.0        # below this an enveloping yard is a corridor
RUN_SPLIT = 18.0            # a straight run longer than this takes a mural drum
POSTERN_W = 1.6             # the back door of a three-sided ward
POSTERN_P = 0.5             # p the three-sided ward has one at all
# The houses that ARE a ring: they never take one of their own, but they may
# hang an outer ward off the face their gate range stands on.
RING_ARCHES = frozenset({"courtyard_house", "double_court", "multi_ward", "enclosure"})
WARD_CHANCE = 0.30          # p a ring house grows that outer ward
SECOND_WARD_P = 0.30        # p an attached plan gets a second ward outside the first
SECOND_WARD_MIN_TIER = 3    # a keep never gets a double wall: two rings of masonry
                            # round a single tower is a royal castle's expense, and
                            # the pair of them dwarfed the keep on the tier-1 sheet
# THE RING IS IN PROPORTION TO THE HOUSE. A tier-1 tower is 14 m across and a
# 29 m yard on every side of it read as a bailey that had mislaid its keep
# (ratios of 3.1 and 3.5 on the sheet). The finished ring's OUTER extent is
# capped at this much of the house's own extent, by tier; a tier with no entry
# is uncapped, a hall or a palace being large enough that a full yard is in
# proportion already.
RING_EXTENT_RATIO = {1: 2.2}
RING_MARGIN_FLOOR = 3.0     # and no side of a capped free ring is tighter than this
GATE_SIDE_P = 0.35          # p the gatehouse leaves the middle of the arc
YARD_DEPTH = (14.0, 30.0)   # how far the D bulges away from the house
ATTACH_FACE_MIN = 9.0       # a face shorter than this cannot anchor a ward at all
MIN_CHORD = 17.0            # below this the attach points are pushed out and stubbed
SNAP_R = 3.0                # pull an attach point this far to reach real masonry
EXT_N = WALL_T + 1.5        # how far the yard region reaches INTO the house before
                            # it is cut away, so the yard meets the house wall flush
TAB_CAP = 16.0              # and the most it will chase a receding face
WARD2_EXT = (10.0, 20.0)    # how far past the inner chord the outer ward's chord runs
WARD2_DEEPER = 12.0         # and how much deeper it must bulge
EXTENT_CAP = 150.0          # a plan wider than this outgrows its grounds
SEG_FLOOR = 5.0             # shorter than this and the arc is not a polyline
YARD_MIN_AREA = 9.0
SEG_JOIN = 4.0              # a diagonal massing run is chained in boxes this long
# what an attached ward may lose to keep the rest of itself (never a gate,
# never a room the archetype laid)
PRUNABLE = frozenset({"inner_court", "battlements", "stairs", "lodging", "guard_room"})

ORDINALS = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh",
            "Eighth", "Ninth", "Tenth", "Eleventh", "Twelfth", "Thirteenth",
            "Fourteenth", "Fifteenth", "Sixteenth", "Seventeenth", "Eighteenth")
SIDE_NAME = {"S": "South", "N": "North", "E": "East", "W": "West"}
COURT_KINDS = frozenset({"courtyard", "inner_court", "kitchen_court", "pleasance"})


def _crc(seed, what: str) -> int:
    return zlib.crc32(f"{seed}:curtain:{what}".encode()) & 0xFFFFFFFF


def _roll(seed, what: str, n: int) -> int:
    """0..n-1, deterministic in the plan seed. Never an rng draw."""
    return _crc(seed, what) % max(1, int(n))


def _chance(seed, what: str, p: float) -> bool:
    return (_crc(seed, what) % 10000) < int(round(p * 10000))


def _curtain_roll(seed, ring_house: bool, p: float | None) -> bool:
    """The legacy seeded roll: ``ward`` for a ring house's outer ward, else
    ``apply`` at the open archetype's ``CHANCE`` probability."""
    if ring_house:
        return _chance(seed, "ward", WARD_CHANCE)
    return _chance(seed, "apply", float(p))


def _extent_limit(plan: dict, house_extent: float) -> float:
    """The outer extent the ring may reach for this plan's tier, or 0.0 when
    the tier is uncapped."""
    ratio = RING_EXTENT_RATIO.get(int(plan.get("tier") or 0))
    if not ratio or house_extent <= 0.0:
        return 0.0
    return ratio * float(house_extent)


def _dbg(msg: str) -> None:
    if os.environ.get("CURTAIN_DEBUG"):
        print(f"[curtain] {msg}")


def _unambiguous(poly: list) -> list:
    """A court entry of FOUR points is ambiguous: ``[x1, y1, x2, y2]`` (a
    rect) and ``[[x, y] * 4]`` (a quad) are both length 4.
    ``geometry.court_shape`` tells them apart by element type, but
    ``sketch.plan_courts`` does not and raises ``float() argument must be a
    string or a real number, not 'list'`` on the first square yard. Split the
    longest edge with a collinear midpoint so a yard ring is never four
    points long — the shape is identical and no reader can guess wrong."""
    if len(poly) != 4:
        return poly
    best = max(range(4), key=lambda i: math.hypot(poly[(i + 1) % 4][0] - poly[i][0],
                                                  poly[(i + 1) % 4][1] - poly[i][1]))
    p, q = poly[best], poly[(best + 1) % 4]
    mid = [round((p[0] + q[0]) / 2.0, 3), round((p[1] + q[1]) / 2.0, 3)]
    return poly[:best + 1] + [mid] + poly[best + 1:]


def _outer_letter(cx: float, cy: float, rx: float, ry: float) -> str:
    """The bed wall of a room on the ring: the compass point from the ring's
    middle out to it. ``bed_positions`` KeyErrors on anything but N/S/E/W."""
    dx, dy = cx - rx, cy - ry
    if abs(dx) >= abs(dy):
        return "E" if dx >= 0 else "W"
    return "N" if dy >= 0 else "S"


def _pick_mode(seed) -> str:
    r = (_crc(seed, "mode") % 10000) / 10000.0
    acc = 0.0
    for name, w in MODE_WEIGHTS:
        acc += w
        if r < acc:
            return name
    return MODE_WEIGHTS[-1][0]


def _attempt(plan: dict, seed, fn, *args) -> bool:
    """Run one builder. Nothing reaches the plan until it returns True, so a
    failed attempt costs the next one nothing."""
    try:
        return bool(fn(plan, seed, *args))
    except Exception as exc:
        if os.environ.get("CURTAIN_DEBUG"):
            import traceback
            traceback.print_exc()
        _dbg(f"{plan.get('fort_id')}: {type(exc).__name__}: {exc}")
        return False


def wrap(plan: dict, seed, manifest: dict | None = None,
         envelope: dict | None = None) -> dict:
    """Wall ``plan`` when the crc roll (or ``envelope``) says yes. In place;
    returns the plan. Records ``plan["curtain"]`` either way, and leaves the
    plan EXACTLY as it found it when anything fails — a castle without its wall
    is a plan, a castle with half a wall is a crash.

    When ``envelope`` is None, behaviour is byte-identical to the legacy path.
    When ``envelope`` is given, ONLY the legacy seeded roll is replaced:
      - a ring archetype always takes the ward-built path and remains walled
        (``curtain=True``; if ``_build_attached`` fails geometrically — e.g.
        combined extent exceeding ``EXTENT_CAP`` — the ring house stands on its
        own integral ranges without an outer ward);
      - an open archetype takes the exact legacy walled path when
        ``walled_at_birth`` is true and the exact legacy unwalled path when
        false.

    An attached ward that will not seat steps down rather than giving up: two
    wards to one, and (for a house that is not itself a ring) one to the free
    ring. A ring house has no free ring to fall back on."""
    if plan.get("curtain"):
        # ONE wall per castle. A caller that wraps a plan twice (the contact
        # sheets patch the archetype AND assemble.solve calls this itself)
        # used to get an attached ward and then a free ring around it, since
        # the second pass only collides on the first pass's KEYS.
        return plan
    arch = plan.get("archetype")
    p = CHANCE.get(arch)
    ring_house = arch in RING_ARCHES
    if p is None and not ring_house:
        plan["curtain"] = False
        return plan

    if envelope is None:
        want = _curtain_roll(seed, ring_house, p)
    elif ring_house:
        # a ring castle IS its own wall: its outer ward is the legacy seeded roll (0.30), never forced - forcing it
        # stacked a south-only ward and a second gate in front of its own door (castle A/B ab_10/ab_11, user 11-15).
        # Its real outer curtain will follow the terrain (PLAN_E section 8, package P4).
        want = _curtain_roll(seed, ring_house, p)
    elif "walled_at_birth" in envelope:
        want = bool(envelope["walled_at_birth"])
    else:
        from db.castle_envelope import WEALTH_MID, wall_decision
        cw = float(envelope.get("county_wealth", WEALTH_MID))
        t = int(plan.get("tier") or 1)
        fid = str(plan.get("fort_id") or "")
        want = wall_decision(fid, t, cw, arch)

    if envelope is not None and not want:
        hb = G.bbox(
            list(G.shape_of(r).bounds) if G.has_shape(r) else r["rect"]
            for r in plan.get("rooms", ())
        )
        plan["_pre_wrap_mirror"] = bool(plan.get("_mirror"))
        if hb is not None:
            plan["_pre_wrap_centre"] = [
                (hb[0] + hb[2]) / 2.0,
                (hb[1] + hb[3]) / 2.0,
            ]

    ok = False
    site = (envelope or {}).get("site")
    if want and site:
        # P4c C3 (D-c): the curtain follows its ground - an outline fitted to the buildable
        # ground round the house; the legacy ring is the fallback, with a note
        so = _site_ring(plan, seed, site, reserved=bool(envelope.get("reserved")))
        # (KR K1) an unwalled keep's line whose runs facing its road are too short for a gatehouse is drawn
        # again a little wider before it falls to the legacy ring (whose gate faces north, not the road)
        for grow in ((2.0, 4.0, 6.0, 8.0) if (so is None and envelope.get("reserved")) else ()):
            s2 = _site_ring(plan, seed, site, reserved=True, grow=grow)
            if s2 is not None and _door_way(plan, seed, s2) and _attempt(copy.deepcopy(plan), seed, _build_outline, s2):
                so = s2
                break
        # (W4) an unwalled keep's would-be curtain leaves its door a path to the gate past the drums
        # (the gate's drums, a mural drum, the house filling its line): a ring that would shut the
        # door in is drawn again with the house's clearance grown, else kept as it was
        for grow in ((1.0, 2.0, 3.0, 4.0) if (so is not None and envelope.get("reserved")
                                              and not _door_way(plan, seed, so)) else ()):
            s2 = _site_ring(plan, seed, site, reserved=True, grow=grow)
            if s2 is not None and _door_way(plan, seed, s2):
                so = s2
                break
        ok = so is not None and _attempt(plan, seed, _build_outline, so)
        if not ok:
            plan.setdefault("site_notes", []).append(
                "the curtain could not follow the ground round this house: the legacy ring")
    if ok:
        pass
    elif ring_house:
        # the enclosure and its cousins: an OUTER WARD off the gate face, or
        # nothing. Never a second ward — one ring outside a ring is enough.
        if want:
            mode = "attached_d" if _chance(seed, "wardmode", 0.6) else "attached_poly"
            ok = _attempt(plan, seed, _build_attached, mode, True, 1)
    elif want:
        mode = _pick_mode(seed)
        if mode != "free":
            if (int(plan.get("tier") or 0) >= SECOND_WARD_MIN_TIER
                    and _chance(seed, "second", SECOND_WARD_P)):
                ok = _attempt(plan, seed, _build_attached, mode, False, 2)
            if not ok:
                ok = _attempt(plan, seed, _build_attached, mode, False, 1)
        if not ok:
            ok = _attempt(plan, seed, _build)
    plan["curtain"] = True if (envelope is not None and ring_house) else bool(ok)
    return plan


# -----------------------------------------------------------------------------


class _New:
    """The bailey under construction. Nothing reaches the plan until the whole
    thing has passed its own overlap and reachability checks."""

    def __init__(self):
        self.rooms: list[dict] = []
        self.doors: list[tuple[str, str]] = []
        self.stairs: list[list[str]] = []
        self.courts: list[list] = []
        self.massing: list[dict] = []
        self.shapes: dict[str, object] = {}

    def room(self, key, name, z, rect, kind, windows="outer", outer="N",
             poly=None, yaw=None, pivot=None, reserved=False, privacy=0,
             role=None):
        r = {"key": key, "name": name, "z": int(z),
             "rect": [round(float(v), 3) for v in rect],
             "kind": kind, "windows": windows, "beds": [], "cradles": 0,
             "owner_cids": [], "reserved": bool(reserved), "privacy": int(privacy),
             "fancy": 0, "outer": outer, "enfilade": False}
        if role is not None:
            r["role"] = role
        elif key == "outer_gate":
            r["role"] = "outer_gate"
        if poly:
            r["poly"] = [[round(float(x), 3), round(float(y), 3)] for x, y in poly]
        if yaw is not None and abs(float(yaw)) > 1e-9:
            r["yaw"] = round(float(yaw), 4)
            r["pivot"] = [round(float(pivot[0]), 3), round(float(pivot[1]), 3)]
        self.rooms.append(r)
        self.shapes[key] = G.shape_of(r)
        return r

    def box(self, kind, bb, h, roof, shape=None):
        m = {"kind": kind, "x1": round(float(bb[0]), 3), "y1": round(float(bb[1]), 3),
             "x2": round(float(bb[2]), 3), "y2": round(float(bb[3]), 3),
             "h": round(float(h), 2), "roof": roof}
        if shape:
            m["shape"] = shape
        self.massing.append(m)

    def door(self, a, b, min_span: float = 0.9) -> bool:
        sa, sb = self.shapes.get(a), self.shapes.get(b)
        if sa is None or sb is None:
            return False
        if P.straight_span(sa, sb) < min_span:
            return False
        self.doors.append((a, b))
        return True


def _build(plan: dict, seed) -> bool:
    from shapely.geometry import Polygon, box as sbox
    from shapely.ops import unary_union

    rooms = plan["rooms"]
    have = {r["key"] for r in rooms}
    by_key = {r["key"]: r for r in rooms}
    old_shapes = {r["key"]: G.shape_of(r) for r in rooms}
    z0 = [r for r in rooms if int(r["z"]) == 0]
    standing = [r for r in rooms if int(r["z"]) >= 0]
    if not z0 or not standing:
        return False

    # 1. THE RING. The house's own footprint at and above ground, padded.
    ups = [old_shapes[r["key"]] for r in standing]
    hb = [min(s.bounds[0] for s in ups), min(s.bounds[1] for s in ups),
          max(s.bounds[2] for s in ups), max(s.bounds[3] for s in ups)]
    house0 = unary_union([old_shapes[r["key"]] for r in z0]).buffer(0)

    m_s = 7.0 + _roll(seed, "margin_s", 8)
    m_n = 5.0 + _roll(seed, "margin_n", 5)
    m_e = 5.0 + _roll(seed, "margin_e", 5)
    m_w = 5.0 + _roll(seed, "margin_w", 5)
    a = APOTHEMS[_roll(seed, "apothem", len(APOTHEMS))]
    # THE RING IN PROPORTION TO THE HOUSE it rings (tier-capped). The margins
    # keep their own ordering and are scaled back together until the finished
    # extent fits, never under RING_MARGIN_FLOOR. What is measured is what the
    # sheet shows, so the budget pays for the drums standing proud of the ring
    # vertices and for the gate porch as well as for the wall itself.
    lim = _extent_limit(plan, max(hb[2] - hb[0], hb[3] - hb[1]))
    if lim:
        spare = 2.0 * WALL_T + 2.0 * max(0.0, a - WALL_T / 2.0)
        for want, pair in (((lim - (hb[3] - hb[1])) - spare - GATE_PORCH, "y"),
                           ((lim - (hb[2] - hb[0])) - spare, "x")):
            a_, b_ = (m_s, m_n) if pair == "y" else (m_w, m_e)
            if a_ + b_ > want:
                f = max(0.0, want) / (a_ + b_)
                a_, b_ = max(RING_MARGIN_FLOOR, a_ * f), max(RING_MARGIN_FLOOR, b_ * f)
                if pair == "y":
                    m_s, m_n = a_, b_
                else:
                    m_w, m_e = a_, b_
    ix1, iy1, ix2, iy2 = hb[0] - m_w, hb[1] - m_s, hb[2] + m_e, hb[3] + m_n
    ox1, oy1, ox2, oy2 = ix1 - WALL_T, iy1 - WALL_T, ix2 + WALL_T, iy2 + WALL_T

    # A tower keep is 13 m across and its ring would be 27: too narrow for two
    # corner drums, two gate drums and a passage between them. The bailey grows
    # east and west until the gatehouse seats, rather than going unwalled.
    need = 6.0 * a + GATE_W + 4.6
    if ox2 - ox1 < need:
        grow = (need - (ox2 - ox1)) / 2.0 + 0.1
        ix1 -= grow
        ix2 += grow
        ox1 -= grow
        ox2 += grow
        m_w += grow
        m_e += grow

    rect_ring = _chance(seed, "ringshape", 0.5)
    square_towers = rect_ring and _chance(seed, "sqtowers", 0.3)

    ring = [(ox1, oy1), (ox2, oy1), (ox2, oy2), (ox1, oy2)]     # CCW from SW
    if not rect_ring:
        c = 8.0 + _roll(seed, "chamfer_len", 7)
        c = min(c, 0.30 * (ox2 - ox1), 0.30 * (oy2 - oy1))
        if c >= 2.0 * a + 1.5:
            which = _roll(seed, "chamfer_which", 3)     # 0 NE, 1 NW, 2 both
            ne = [(ox2, oy2 - c), (ox2 - c, oy2)] if which in (0, 2) else [(ox2, oy2)]
            nw = [(ox1 + c, oy2), (ox1, oy2 - c)] if which in (1, 2) else [(ox1, oy2)]
            ring = [(ox1, oy1), (ox2, oy1)] + ne + nw
            square_towers = False
        else:
            rect_ring = True

    n = len(ring)
    eu, en, elen = [], [], []
    for i in range(n):
        A, B = ring[i], ring[(i + 1) % n]
        dx, dy = B[0] - A[0], B[1] - A[1]
        L = math.hypot(dx, dy)
        if L < 2.0 * a + MIN_WALK + 1.0:
            _dbg(f"ring edge {i} only {L:.1f} m")
            return False
        eu.append((dx / L, dy / L))
        en.append((-dy / L, dx / L))            # CCW: the left normal points inward
        elen.append(L)

    # a tower sits ON its vertex but offset half a wall inward, so the walk
    # band [0, WALL_T] lands in the middle of the tower's face
    ctr = []
    for i in range(n):
        na, nb = en[(i - 1) % n], en[i]
        d = na[0] * nb[0] + na[1] * nb[1]
        mx, my = (na[0] + nb[0]) / (1.0 + d), (na[1] + nb[1]) / (1.0 + d)
        ctr.append((ring[i][0] + WALL_T / 2 * mx, ring[i][1] + WALL_T / 2 * my))

    rx, ry = (ox1 + ox2) / 2.0, (oy1 + oy2) / 2.0
    new = _New()

    def drum(cx, cy):
        if square_towers:
            return Polygon([(cx - a, cy - a), (cx + a, cy - a),
                            (cx + a, cy + a), (cx - a, cy + a)])
        poly, _r = G.round_tower(cx, cy, a, sides=8)
        return Polygon([(x, y) for x, y in poly])

    # 2. THE GATEHOUSE, on the south wall at the house's own front door.
    gx = float(plan["entrance"]["x"])
    if _chance(seed, "gate_offset", 0.4):
        gx += (_roll(seed, "gate_dx", 9) - 4) / 4.0 * ((ix2 - ix1) / 6.0)
    lo = ctr[0][0] + a + 1.0 + GATE_W / 2 + 2 * a
    hi = ctr[1][0] - a - 1.0 - GATE_W / 2 - 2 * a
    if lo > hi:
        _dbg("south wall too short for a gatehouse")
        return False
    gx = round(min(max(gx, lo), hi), 3)

    gate_key = "gate_passage" if "gate_passage" not in have else "outer_gate"
    gate_kind = "gate_passage"
    gate_name = "Gate Passage" if gate_key == "gate_passage" else "Outer Gate"
    gate_role = "outer_gate" if gate_key == "outer_gate" else None
    gate_rect = [gx - GATE_W / 2, oy1 - GATE_PORCH, gx + GATE_W / 2, iy1]
    new.room(gate_key, gate_name, 0, gate_rect, gate_kind, windows="none", outer="S",
             role=gate_role)

    towers = []     # (key_stem, ordinal, shape)
    for i in range(n):
        towers.append((f"ct{i}", i, drum(*ctr[i])))
    g_ctr = [(gx - GATE_W / 2 - a, iy1 - WALL_T / 2), (gx + GATE_W / 2 + a, iy1 - WALL_T / 2)]
    for k, (cx, cy) in enumerate(g_ctr):
        towers.append((f"gt{k}", n + k, drum(cx, cy)))

    # 3. THE TOWERS: a stacked stair cell plus a lodging, or a stair turret.
    for stem, idx, shp in towers:
        if any(f"{stem}_{z}" in have or f"{stem}_room_{z}" in have for z in (0, 1)):
            _dbg(f"key {stem} already taken")
            return False
        sc, sy = shp.centroid.x, shp.centroid.y
        letter = _outer_letter(sc, sy, rx, ry)
        ord_w = ORDINALS[idx % len(ORDINALS)]
        split = P.split_tower(shp, cell=STAIR_CELL, prefer=(rx, ry))
        if split is None:
            # too small to cut: the whole drum is a stair turret
            rect = P.inscribed_box(shp)
            if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                _dbg(f"tower {stem} has no usable rect")
                return False
            poly = P.ring_of(shp)
            for z in (0, 1):
                new.room(f"{stem}_{z}", f"{ord_w} Stair Turret", z, rect, "stairs",
                         windows="outer", outer=letter, poly=poly)
        else:
            for z in (0, 1):
                new.room(f"{stem}_{z}", f"{ord_w} Tower Stair", z, split["stair_rect"],
                         "stairs", windows="outer", outer=letter)
                nm = f"{ord_w} Tower Lodging" if z == 0 else f"{ord_w} Upper Tower Room"
                new.room(f"{stem}_room_{z}", nm, z, split["chamber_rect"], "lodging",
                         windows="outer", outer=letter, poly=split["chamber_poly"],
                         reserved=True, privacy=3)
                if not new.door(f"{stem}_{z}", f"{stem}_room_{z}"):
                    _dbg(f"tower {stem} z{z}: stair and chamber share no wall")
                    return False
        new.stairs.append([f"{stem}_0", f"{stem}_1"])
        bb = shp.bounds
        new.box("tower", bb, BASE_H + STOREY_H + 2.5, "merlons",
                None if square_towers else "cyl")

    wall_h = BASE_H + STOREY_H
    for k in (0, 1):
        new.door(f"gt{k}_0", gate_key) or new.door(f"gt{k}_room_0", gate_key)
    new.box("gate", [gate_rect[0] - 0.2, gate_rect[1] - 0.2,
                     gate_rect[2] + 0.2, gate_rect[3] + 0.2], wall_h + 1.8, "merlons")

    # 4. THE CURTAIN EDGES: masonry below, a wall walk on z1.
    walk_i = 0
    for i in range(n):
        A = ring[i]
        u, nv, L = eu[i], en[i], elen[i]
        t0 = (ctr[i][0] - ring[i][0]) * u[0] + (ctr[i][1] - ring[i][1]) * u[1] + a
        j = (i + 1) % n
        t1 = L + (ctr[j][0] - ring[j][0]) * u[0] + (ctr[j][1] - ring[j][1]) * u[1] - a
        runs = [(t0, t1)]
        if i == 0:      # the south wall is broken by the gatehouse
            gl = (gx - GATE_W / 2 - 2 * a) - A[0]
            gr = (gx + GATE_W / 2 + 2 * a) - A[0]
            runs = [(t0, gl), (gr, t1)]
        for (s0, s1) in runs:
            if s1 - s0 < MIN_WALK:
                continue
            org = (A[0] + u[0] * s0, A[1] + u[1] * s0)
            st = Strip(key=f"cw{i}", origin=org, axis=u, depth=WALL_T, run=(0.0, s1 - s0))
            f = st.room_fields(0.0, 0.0, s1 - s0, WALL_T)
            key = f"cw_walk_{walk_i}"
            if key in have:
                return False
            new.room(key, f"{ORDINALS[walk_i % len(ORDINALS)]} Wall Walk", 1,
                     f["rect"], "battlements", windows="none",
                     outer=_outer_letter(org[0] + u[0] * (s1 - s0) / 2 + nv[0],
                                         org[1] + u[1] * (s1 - s0) / 2 + nv[1], rx, ry),
                     yaw=f.get("yaw"), pivot=f.get("pivot"))
            walk_i += 1
        # the masonry under it: axis edges take one box, a 45 degree edge a
        # chain of them (the massing format is axis-aligned boxes only —
        # castle_plan._write_footprint and SettlementTier both read x1/y1/x2/y2
        # and there is no yaw on a block)
        for (s0, s1) in runs:
            if s1 - s0 < 0.5:
                continue
            diag = abs(u[0]) > 1e-6 and abs(u[1]) > 1e-6
            steps = max(1, int(math.ceil((s1 - s0) / 4.0))) if diag else 1
            for q in range(steps):
                q0 = s0 + (s1 - s0) * q / steps
                q1 = s0 + (s1 - s0) * (q + 1) / steps
                pts = [(A[0] + u[0] * t + nv[0] * v, A[1] + u[1] * t + nv[1] * v)
                       for t in (q0, q1) for v in (0.0, WALL_T)]
                new.box("wall", [min(p[0] for p in pts), min(p[1] for p in pts),
                                 max(p[0] for p in pts), max(p[1] for p in pts)],
                        wall_h, "merlons")

    # 5. A PORTER'S LODGE, only where the house has none.
    porter_key = None
    if not any(r["kind"] == "porter_lodge" for r in rooms):
        inner_ring = Polygon(ring).buffer(-WALL_T, join_style=2, mitre_limit=8.0)
        blockers = unary_union([house0] + [s for _k, _i, s in towers])
        for sgn in (1, -1):
            x0 = gx + sgn * (GATE_W / 2 + 2 * a)
            pr = [min(x0, x0 + sgn * 3.6), iy1, max(x0, x0 + sgn * 3.6), iy1 + 3.6]
            pb = sbox(*pr)
            if inner_ring.contains(pb.buffer(-0.05)) and pb.intersection(blockers).area < 0.02:
                porter_key = "cw_porter"
                new.room(porter_key, "Porter's Lodge", 0, pr, "porter_lodge",
                         windows="court", outer="S")
                new.box("range", pr, wall_h, "gable")
                break

    # 6. THE YARDS: the ring's inside, less the house, the towers and the gate.
    inner = Polygon(ring).buffer(-WALL_T, join_style=2, mitre_limit=8.0)
    eat = [house0] + [s for _k, _i, s in towers]
    if porter_key:
        eat.append(new.shapes[porter_key])
    region = inner.difference(unary_union(eat).buffer(0)).buffer(0)
    # The bailey is quartered by the four WEDGES from the ring's middle out
    # through its bbox corners, not by bands off the house's bbox: a house
    # with a rotated pavilion on each corner (the manor) touches its own bbox
    # at four POINTS, and bands off that bbox left the ground between the
    # corners in no band at all — the bailey then shared no wall with the
    # house and the wrap was refused. Wedges tile the whole interior.
    corners = {"SW": (ox1, oy1), "SE": (ox2, oy1), "NE": (ox2, oy2), "NW": (ox1, oy2)}

    def wedge(c0, c1):
        p0, p1 = corners[c0], corners[c1]
        return Polygon([(rx, ry),
                        (rx + (p0[0] - rx) * 4.0, ry + (p0[1] - ry) * 4.0),
                        (rx + (p1[0] - rx) * 4.0, ry + (p1[1] - ry) * 4.0)])

    bands = [("S", region.intersection(wedge("SW", "SE")), 0),
             ("E", region.intersection(wedge("SE", "NE")), 1),
             ("N", region.intersection(wedge("NE", "NW")), 0),
             ("W", region.intersection(wedge("NW", "SW")), 1)]
    yards: list[str] = []
    yard_poly: dict[str, list] = {}
    for side, reg, axis in bands:
        # THE NAV CAP IS ON BOTH AXES. A wedge was cut only along its own
        # band's axis, so the west yard of a wide palace came out 41 m across
        # the other way and the audit threw the plan out.
        pieces = []
        for g0 in P.cap_pieces(reg, axis, cap=COURT_CAP):
            pieces.extend(P.cap_pieces(g0, 1 - axis, cap=COURT_CAP))
        pieces = [g for g in pieces if not g.interiors]
        for k, g in enumerate(pieces):
            rect = P.inscribed_box(g, clear=0.05)
            if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                continue
            # THE RING A ROOM CAN CARRY (bugs-1130 CHAIRS4): a hairline crack
            # between a turned wing and a drum leaves this piece a zero-width
            # spike; ring_of kept it, the rounded ring crossed itself and the
            # overlap audit threw (T4 s18 lost its attempt 0). _room_ring is
            # what the attached wards already use for the same cut.
            ring = _room_ring(g)
            if ring is None:
                continue
            key = f"cw_yard_{side.lower()}{k}"
            if key in have:
                return False
            nm = (f"{SIDE_NAME[side]} Court" if len(pieces) == 1
                  else f"{ORDINALS[k % len(ORDINALS)]} {SIDE_NAME[side]} Court")
            poly = _unambiguous(ring)
            new.room(key, nm, 0, rect, "inner_court", windows="none",
                     outer=side, poly=poly)
            yard_poly[key] = poly
            yards.append(key)
    if not yards:
        _dbg("the ring left no yard")
        return False

    # 7. THE DOORS. Yard to yard, yard to tower, yard to gate, walk to tower.
    for i in range(len(yards)):
        for j in range(i + 1, len(yards)):
            new.door(yards[i], yards[j])
    for y in yards:
        new.door(y, gate_key)
        if porter_key:
            new.door(y, porter_key)
        for stem, _i, _s in towers:
            new.door(y, f"{stem}_0")
            new.door(y, f"{stem}_room_0")
    for r in list(new.rooms):
        if r["kind"] != "battlements":
            continue
        for stem, _i, _s in towers:
            new.door(r["key"], f"{stem}_1")
            new.door(r["key"], f"{stem}_room_1")

    # the house: its old front door, and anything that already opened onto a
    # court, now open onto the bailey instead
    old_ent_key = plan["entrance"]["room"]
    court_keys = {r["key"] for r in rooms if r["kind"] in COURT_KINDS}
    outward = {old_ent_key}
    for d in plan["doors"]:
        if d["a"] in court_keys:
            outward.add(d["b"])
        if d["b"] in court_keys:
            outward.add(d["a"])
    joined = 0
    for k in sorted(outward):
        r = by_key.get(k)
        if r is None or int(r["z"]) != 0:
            continue
        for y in yards:
            if P.straight_span(old_shapes[k], new.shapes[y]) >= 0.9:
                new.doors.append((y, k))
                joined += 1
    if joined == 0:
        # nothing qualified: hang one door on the widest wall the bailey shares
        best = None
        for r in z0:
            for y in yards:
                s = P.straight_span(old_shapes[r["key"]], new.shapes[y])
                if s >= 0.9 and (best is None or s > best[0]):
                    best = (s, y, r["key"])
        if best is None:
            _dbg("the bailey shares no wall with the house")
            return False
        new.doors.append((best[1], best[2]))

    # 8. SELF-AUDIT before anything is committed.
    all_shapes = dict(old_shapes)
    for k, s in new.shapes.items():
        if k in all_shapes:
            return False
        all_shapes[k] = s
    z_of = {r["key"]: int(r["z"]) for r in rooms}
    z_of.update({r["key"]: int(r["z"]) for r in new.rooms})
    for nr in new.rooms:
        sa = new.shapes[nr["key"]]
        ba = sa.bounds
        for other, sb in all_shapes.items():
            if other == nr["key"] or z_of[other] != nr["z"]:
                continue
            bb = sb.bounds
            if ba[2] <= bb[0] + 1e-9 or bb[2] <= ba[0] + 1e-9 \
                    or ba[3] <= bb[1] + 1e-9 or bb[3] <= ba[1] + 1e-9:
                continue
            if sa.intersection(sb).area > 0.05:
                _dbg(f"overlap {nr['key']}/{other} z{nr['z']}")
                return False

    kind_of = {r["key"]: r["kind"] for r in new.rooms}

    def reach() -> set:
        adj: dict[str, set] = {k: set() for k in all_shapes}
        for d in plan["doors"]:
            if d["a"] in adj and d["b"] in adj:
                adj[d["a"]].add(d["b"])
                adj[d["b"]].add(d["a"])
        for pair in list(plan.get("stairs", [])) + new.stairs:
            if pair[0] in adj and pair[1] in adj:
                adj[pair[0]].add(pair[1])
                adj[pair[1]].add(pair[0])
        for x, y in new.doors:
            if x in adj and y in adj:
                adj[x].add(y)
                adj[y].add(x)
        seen, frontier = set(), [gate_key]
        while frontier:
            k = frontier.pop()
            if k in seen:
                continue
            seen.add(k)
            frontier.extend(adj[k] - seen)
        return seen

    # a yard the house has pinched off from its neighbours, or a wall walk
    # whose towers both went to stair turrets, is dropped rather than losing
    # the whole bailey; anything else unreachable IS the whole bailey's bug
    for _ in range(4):
        lost = set(all_shapes) - reach()
        if not lost:
            break
        if any(kind_of.get(k) not in ("inner_court", "battlements") for k in lost):
            _dbg(f"unreachable from the gate: {sorted(lost)[:6]}")
            return False
        new.rooms = [r for r in new.rooms if r["key"] not in lost]
        new.doors = [(x, y) for x, y in new.doors if x not in lost and y not in lost]
        for k in lost:
            new.shapes.pop(k, None)
            all_shapes.pop(k, None)
            yard_poly.pop(k, None)
        yards = [y for y in yards if y not in lost]
    else:
        _dbg("could not prune the bailey to one reachable piece")
        return False
    if not yards:
        _dbg("every yard was pinched off")
        return False

    # 9. COMMIT.
    plan["rooms"].extend(new.rooms)
    for x, y in new.doors:
        plan["doors"].append({"a": x, "b": y, "x": 0.0, "y": 0.0,
                              "locked": False, "lock_dc": 0, "kind": "door"})
    plan.setdefault("stairs", []).extend(new.stairs)
    plan.setdefault("courts", []).extend(yard_poly[y] for y in yards)
    plan.setdefault("massing", []).extend(new.massing)
    plan["entrance"] = {"room": gate_key, "x": round(gx, 3),
                        "y": round(oy1 - GATE_PORCH, 3), "kind": "portal"}
    plan["storeys"] = max(int(plan.get("storeys") or 1), 2)
    plan.setdefault("style", {})["curtain"] = {
        "mode": "free",
        "attach_side": None,
        "sides": n,
        "shape": "rect" if rect_ring else "chamfered",
        "towers": len(towers),
        "tower_shape": "square" if square_towers else "octagon",
        "apothem": a,
        "thickness": WALL_T,
        "wall_h": wall_h,
        "yards": len(yards),
        "margins": {"S": m_s, "N": m_n, "E": m_e, "W": m_w},
    }
    return True


# -----------------------------------------------------------------------------
# THE ATTACHED WARD: a curtain that leaves the house at two of its corners
# -----------------------------------------------------------------------------


def _snap(house0, pt: tuple, mid: str | None = None, corner: str | None = None) -> tuple | None:
    """An attach point pulled onto the nearest real room vertex within
    ``SNAP_R``. The bbox corner is a guess about where the house ends; a room
    vertex IS where it ends, and the curtain has to spring from masonry.
    (bug inbox 10-21 eve: it used to hand the bbox guess back when no vertex
    was near, and the curtain then sprang from thin air; now it returns None
    and the caller refuses the ward.) ``mid`` marks a flank anchor that is not
    a corner ("W" or "E"): it stands on the face's own line, so it keeps its
    y when that line is masonry there, and only else looks for a vertex.
    ``corner`` ("SW" "SE" "NW" "NE") names the bbox corner: where no vertex is
    within ``SNAP_R`` (the ground floor stands back from an upper floor's
    corner) the anchor is the house's OUTERMOST vertex on that corner's own
    faces, never a point in the air; ``_lay`` then refuses a wall that would
    cross the house from it."""
    if mid:
        geoms0 = ([house0] if house0.geom_type == "Polygon"
                  else [g for g in getattr(house0, "geoms", []) if g.geom_type == "Polygon"])
        for g in geoms0:
            from shapely.geometry import Point
            if g.exterior.distance(Point(float(pt[0]), float(pt[1]))) <= 0.3:
                return (float(pt[0]), float(pt[1]))
    best, bd = None, SNAP_R
    geoms = ([house0] if house0.geom_type == "Polygon"
             else [g for g in getattr(house0, "geoms", []) if g.geom_type == "Polygon"])
    for g in geoms:
        for x, y in g.exterior.coords:
            d = math.hypot(float(x) - pt[0], float(y) - pt[1])
            if d < bd:
                best, bd = (float(x), float(y)), d
    if best is None and corner:
        vs = [(float(x), float(y)) for g in geoms for x, y in g.exterior.coords]
        if vs:
            xs, ys = [v[0] for v in vs], [v[1] for v in vs]
            west, south = "W" in corner, "S" in corner
            fx = min(xs) if west else max(xs)
            fy = min(ys) if south else max(ys)
            # the vertices on the corner's two faces: the face column (west or
            # east) taking its southmost / northmost, the face row (south or
            # north) taking its westmost / eastmost; the nearer to the corner
            col = [v for v in vs if abs(v[0] - fx) < 0.3]
            row = [v for v in vs if abs(v[1] - fy) < 0.3]
            cands = []
            if col:
                cands.append(min(col, key=lambda v: v[1]) if south else max(col, key=lambda v: v[1]))
            if row:
                cands.append(min(row, key=lambda v: v[0]) if west else max(row, key=lambda v: v[0]))
            if cands:
                best = min(cands, key=lambda v: math.hypot(v[0] - pt[0], v[1] - pt[1]))
    return best


def _attach_side(plan: dict, hb) -> str:
    """The face the ward hangs off: the one the plan's own front door is on.
    A face too short to anchor anything defers to the longest one — and since
    ``finish`` never rotates the frame, a ward that would not then face south
    is refused by the caller."""
    ent = plan.get("entrance") or {}
    ex, ey = float(ent.get("x", 0.0)), float(ent.get("y", 0.0))
    d = {"S": abs(ey - hb[1]), "N": abs(hb[3] - ey),
         "W": abs(ex - hb[0]), "E": abs(hb[2] - ex)}
    side = min(sorted(d), key=lambda s: d[s])
    face = {"S": hb[2] - hb[0], "N": hb[2] - hb[0],
            "E": hb[3] - hb[1], "W": hb[3] - hb[1]}
    if face[side] < ATTACH_FACE_MIN:
        side = max(sorted(face), key=lambda s: face[s])
    return side


def _pick_wrap(seed) -> str:
    r = (_crc(seed, "wrap") % 10000) / 10000.0
    acc = 0.0
    for name, w in WRAP_WEIGHTS:
        acc += w
        if r < acc:
            return name
    return WRAP_WEIGHTS[-1][0]


def _wrap_anchors(wrapk: str, side_w: bool, hb, house0) -> tuple:
    """The two points of the house outline the wall springs from, in the
    order the ring is traversed COUNTER-CLOCKWISE: down the west flank, east
    along the front, up the east flank. ``en`` (the left normal) must point
    at the yard, and only that order gives it."""
    x1, y1, x2, y2 = hb[0], hb[1], hb[2], hb[3]
    my = (y1 + y2) / 2.0
    if wrapk == "three":
        a, b, ca, cb = (x1, y2), (x2, y2), "NW", "NE"
    elif wrapk == "front_flank":
        a, b, ca, cb = (((x1, y2), (x2, y1), "NW", "SE") if side_w
                        else ((x1, y1), (x2, y2), "SW", "NE"))
    elif wrapk == "half":
        a, b, ca, cb = (((x1, my), (x2, y1), None, "SE") if side_w
                        else ((x1, y1), (x2, my), "SW", None))
    else:
        a, b, ca, cb = (x1, y1), (x2, y1), "SW", "SE"
    # a flank anchor at ``my`` is not a corner of the house (bug inbox 10-21 eve)
    mid_a = "W" if (wrapk == "half" and side_w) else None
    mid_b = "E" if (wrapk == "half" and not side_w) else None
    return _snap(house0, a, mid_a, ca), _snap(house0, b, mid_b, cb)


def _wrap_corners(wrapk: str, side_w: bool, hb, d: float) -> list:
    """The padded-bbox corners the ring rounds, between the two anchors."""
    x1, y1, x2, y2 = hb[0], hb[1], hb[2], hb[3]
    my = (y1 + y2) / 2.0
    sw, se = (x1 - d, y1 - d), (x2 + d, y1 - d)
    nw, ne = (x1 - d, y2 + d), (x2 + d, y2 + d)
    mw, me = (x1 - d, my), (x2 + d, my)
    if wrapk == "three":
        return [nw, sw, se, ne]
    if wrapk == "front_flank":
        return [nw, sw, se] if side_w else [sw, se, ne]
    if wrapk == "half":
        return [mw, sw, se] if side_w else [sw, se, me]
    return [sw, se]


def _wrap_points(wrapk: str, side_w: bool, hb, aw: tuple, ae: tuple, d: float,
                 mode: str, seed, tag: str, shrink: int) -> list | None:
    """The wall polyline for an ENVELOPING ward: the house's bbox padded by
    the yard depth on the enclosed sides, its corners chamfered (a flat cut
    for the polygon mode, a three-point round for the D), its long runs split
    so a mural drum stands halfway along them, springing from ``aw`` and
    dying into ``ae``. CCW, so the left normal of every edge faces the yard."""
    corners = _wrap_corners(wrapk, side_w, hb, d)
    path = [tuple(aw)] + [tuple(c) for c in corners] + [tuple(ae)]
    cx, cy = (hb[0] + hb[2]) / 2.0, (hb[1] + hb[3]) / 2.0

    def push_out(p, amt):
        vx, vy = p[0] - cx, p[1] - cy
        n = math.hypot(vx, vy) or 1.0
        return (p[0] + vx / n * amt, p[1] + vy / n * amt)

    n_cut = 1 if shrink >= 2 else (2 if (shrink or mode == "attached_poly") else 3)
    out = [path[0]]
    for i in range(1, len(path) - 1):
        pv, c, nx = path[i - 1], path[i], path[i + 1]
        lp = math.hypot(c[0] - pv[0], c[1] - pv[1])
        ln = math.hypot(nx[0] - c[0], nx[1] - c[1])
        if lp < 0.1 or ln < 0.1:
            return None
        cham = max(3.0, min(0.62 * d, 0.40 * lp, 0.40 * ln))
        c1 = (c[0] + (pv[0] - c[0]) / lp * cham, c[1] + (pv[1] - c[1]) / lp * cham)
        c2 = (c[0] + (nx[0] - c[0]) / ln * cham, c[1] + (nx[1] - c[1]) / ln * cham)
        if n_cut <= 1:
            pts = [c]
        elif n_cut == 2:
            pts = [c1, c2]
        else:                                   # a quadratic through the corner
            t = 0.5
            pts = [c1,
                   ((1 - t) ** 2 * c1[0] + 2 * t * (1 - t) * c[0] + t * t * c2[0],
                    (1 - t) ** 2 * c1[1] + 2 * t * (1 - t) * c[1] + t * t * c2[1]),
                   c2]
        if mode == "attached_poly":
            pts = [push_out(p, ((_roll(seed, f"{tag}wj{i}{j}", 21) - 10) / 10.0) * 0.10 * d)
                   for j, p in enumerate(pts)]
        out.extend(pts)
    out.append(path[-1])

    # a long straight run carries a drum halfway along it, the way a curtain does
    verts = [out[0]]
    for i in range(len(out) - 1):
        A_, B_ = out[i], out[i + 1]
        L = math.hypot(B_[0] - A_[0], B_[1] - A_[1])
        n = 1 if shrink >= 2 else max(1, int(L // RUN_SPLIT))
        for q in range(1, n):
            p = (A_[0] + (B_[0] - A_[0]) * q / n, A_[1] + (B_[1] - A_[1]) * q / n)
            if mode == "attached_poly":
                p = push_out(p, ((_roll(seed, f"{tag}ws{i}{q}", 21) - 10) / 10.0) * 0.06 * d)
            verts.append(p)
        verts.append(B_)

    for i in range(len(verts) - 1):
        if math.hypot(verts[i + 1][0] - verts[i][0],
                      verts[i + 1][1] - verts[i][1]) < SEG_FLOOR * 0.6:
            return None
    from shapely.geometry import Polygon
    try:
        g = Polygon(list(verts) + [(cx, cy)])
    except Exception:
        return None
    if not g.is_valid or g.area < 100.0:
        return None
    return verts


def _arc_points(aw: tuple, ae: tuple, ext: float, depth: float, k: int,
                jitter) -> tuple:
    """The bulge: ``k`` straight segments from A to B, a half-ellipse of
    semi-axes (chord/2, depth) sampled at even angles. ``jitter`` (or None)
    returns ``(d_theta, reach)`` per interior joint; the caller backs it off
    until the bulge comes back convex."""
    dx, dy = ae[0] - aw[0], ae[1] - aw[1]
    L0 = math.hypot(dx, dy) or 1.0
    e1 = (dx / L0, dy / L0)                 # along the chord, west to east
    e2 = (e1[1], -e1[0])                    # away from the house
    A = (aw[0] - e1[0] * ext, aw[1] - e1[1] * ext)
    B = (ae[0] + e1[0] * ext, ae[1] + e1[1] * ext)
    mx, my = (A[0] + B[0]) / 2.0, (A[1] + B[1]) / 2.0
    half = (L0 + 2.0 * ext) / 2.0
    pts = [A]
    for i in range(1, k):
        th = math.pi * (1.0 - i / float(k))
        reach = 1.0
        if jitter is not None:
            dth, reach = jitter(i)
            th += dth
        c, s = math.cos(th), math.sin(th)
        pts.append((mx + e1[0] * half * c + e2[0] * depth * reach * s,
                    my + e1[1] * half * c + e2[1] * depth * reach * s))
    pts.append(B)
    return pts, e1, e2


def _convex_enough(pts: list) -> bool:
    from shapely.geometry import Polygon
    try:
        g = Polygon(pts)
    except Exception:
        return False
    if not g.is_valid or g.area < 40.0:
        return False
    return (g.convex_hull.area - g.area) < 0.6


def _chain_boxes(new: "_New", kind: str, base: tuple, u: tuple, nv: tuple,
                 t0: float, t1: float, v0: float, v1: float, h: float, roof: str) -> None:
    """Masonry along a run of wall. The massing format is axis-aligned boxes
    only (``castle_plan._write_footprint`` and ``SettlementTier`` both read
    x1/y1/x2/y2 and a block carries no yaw), so a run that is not on an axis
    is laid as a chain of them."""
    if t1 - t0 < 0.4:
        return
    diag = abs(u[0]) > 1e-6 and abs(u[1]) > 1e-6
    steps = max(1, int(math.ceil((t1 - t0) / SEG_JOIN))) if diag else 1
    for q in range(steps):
        q0 = t0 + (t1 - t0) * q / steps
        q1 = t0 + (t1 - t0) * (q + 1) / steps
        pts = [(base[0] + u[0] * t + nv[0] * v, base[1] + u[1] * t + nv[1] * v)
               for t in (q0, q1) for v in (v0, v1)]
        new.box(kind, [min(p[0] for p in pts), min(p[1] for p in pts),
                       max(p[0] for p in pts), max(p[1] for p in pts)], h, roof)


def _wall_band(base: tuple, u: tuple, nv: tuple, t0: float, t1: float):
    from shapely.geometry import Polygon
    return Polygon([(base[0] + u[0] * t0, base[1] + u[1] * t0),
                    (base[0] + u[0] * t1, base[1] + u[1] * t1),
                    (base[0] + u[0] * t1 + nv[0] * WALL_T,
                     base[1] + u[1] * t1 + nv[1] * WALL_T),
                    (base[0] + u[0] * t0 + nv[0] * WALL_T,
                     base[1] + u[1] * t0 + nv[1] * WALL_T)])


def _free_bands(base: tuple, u: tuple, nv: tuple, L: float, blockers,
                min_len: float) -> list:
    """The wall band along one edge MINUS everything already standing in it,
    as polygons.

    The free ring can lay its walks as straight rectangles inset by a tower's
    apothem: its walls run on the axes and its octagons show them a flat face
    square on. An arc meets a drum at whatever angle it likes, and a
    rectangle inset far enough not to overlap the drum shares NO STRAIGHT
    WALL with it — the walk gets no door, cannot be reached from the gate,
    and is pruned. Every attached ward came out with its towers and no
    battlements at all. Cut the walk out of the band instead and its end IS
    the drum's own face."""
    free = _wall_band(base, u, nv, 0.0, L).difference(blockers)

    def polys(f):
        return ([f] if f.geom_type == "Polygon"
                else [g for g in getattr(f, "geoms", []) if g.geom_type == "Polygon"])
    # A GATE EXACTLY WALL-DEEP CUTS THE BAND TO A HAIRLINE, NOT IN TWO (bugs-1130
    # CHAIRS4): its inner face lies on the band's inner edge to within float
    # noise, so the difference keeps both halves joined by a neck microns wide
    # along that edge. GEOS calls it valid; rounded to the millimetre it
    # crosses itself and the overlap audit throws, silently costing the castle
    # its attempt (T1 s4/s5 lost their curtains). The gate breaks the walk, so
    # open any such neck: the halves become the two walks they always were.
    opened = free.buffer(-0.01, join_style=2, mitre_limit=4.0).buffer(
        0.01, join_style=2, mitre_limit=4.0)
    parts = polys(free)
    if len(polys(opened)) > len(parts):
        parts = polys(opened)
    out = []
    for g in parts:
        if g.is_empty or g.area < min_len * WALL_T * 0.4:
            continue
        ts = [(float(x) - base[0]) * u[0] + (float(y) - base[1]) * u[1]
              for x, y in g.exterior.coords]
        if max(ts) - min(ts) < min_len:
            continue
        out.append((min(ts), g))
    out.sort(key=lambda z: z[0])
    return [g for _t, g in out]


def _free_runs(base: tuple, u: tuple, nv: tuple, L: float, blockers,
               min_len: float) -> list:
    """The stretches of one wall edge whose 2 m band is clear of everything
    already standing — the drums on its two ends, the house it dies into, a
    gatehouse already placed.

    The free ring could inset a fixed apothem because its walls run on the
    axes and its octagons show them a flat face. An arc meets no drum square,
    a drum at an attach point has had the house cut out of it, and a wall
    that springs from a house corner runs beside rooms that are already
    there: the only honest answer is to subtract them and measure what is
    left. The projection of a leftover piece can still overhang a corner, so
    each run is trimmed 0.4 m at a time from its guiltier end until the band
    really is clear."""
    from shapely.geometry import Polygon

    def band(t0: float, t1: float):
        return Polygon([(base[0] + u[0] * t0, base[1] + u[1] * t0),
                        (base[0] + u[0] * t1, base[1] + u[1] * t1),
                        (base[0] + u[0] * t1 + nv[0] * WALL_T,
                         base[1] + u[1] * t1 + nv[1] * WALL_T),
                        (base[0] + u[0] * t0 + nv[0] * WALL_T,
                         base[1] + u[1] * t0 + nv[1] * WALL_T)])

    free = band(0.0, L).difference(blockers)
    parts = ([free] if free.geom_type == "Polygon"
             else [g for g in getattr(free, "geoms", []) if g.geom_type == "Polygon"])
    out = []
    for g in parts:
        if g.is_empty or g.area < 0.5:
            continue
        ts = [(float(x) - base[0]) * u[0] + (float(y) - base[1]) * u[1]
              for x, y in g.exterior.coords]
        t0, t1 = max(0.0, min(ts)), min(L, max(ts))
        for _ in range(16):
            if t1 - t0 < min_len:
                break
            if band(t0, t1).intersection(blockers).area <= 0.05:
                break
            if (band(t0, t0 + 0.5).intersection(blockers).area
                    >= band(t1 - 0.5, t1).intersection(blockers).area):
                t0 += 0.4
            else:
                t1 -= 0.4
        if t1 - t0 >= min_len:
            out.append((round(t0, 3), round(t1, 3)))
    out.sort()
    return out


def _valid_ring(pts) -> bool:
    """Can shapely still read this ring once it has been rounded to the
    millimetre? A cut leaves vertices a tenth of a millimetre apart and the
    rounded ring then pinches itself; an invalid polygon raises
    TopologyException out of the overlap audit, which is a crash and not a
    refusal."""
    from shapely.geometry import Polygon
    try:
        g = Polygon([(float(x), float(y)) for x, y in pts])
    except Exception:
        return False
    return bool(g.is_valid) and g.area > 1.0


def _room_ring(g):
    """A cut piece's ring as a ROOM can carry it: rounded to the millimetre
    and still a valid simple polygon. Near-coincident vertices are simplified
    away a few millimetres at a time until the rounding stops pinching it.
    None when nothing works — better a ward one yard short than a crash."""
    from shapely.geometry import Polygon
    cands = [g if tol <= 0.0 else g.simplify(tol, preserve_topology=True)
             for tol in (0.0, 0.004, 0.012, 0.03)]
    # A cut against two tangent drums leaves a ring that TOUCHES ITSELF at one
    # vertex. Simplify cannot see that — the point is a real corner — so the
    # pinch is opened by eroding and putting the ground straight back, on
    # mitred joins so the corners stay corners and the yard keeps the wall.
    for e in (0.01, 0.025, 0.05):
        cands.append(g.buffer(-e, join_style=2, mitre_limit=4.0)
                     .buffer(e, join_style=2, mitre_limit=4.0)
                     .simplify(0.012, preserve_topology=True))
    for h in cands:
        h = P.largest(h.buffer(0))
        if h.is_empty or h.geom_type != "Polygon" or h.interiors:
            continue
        ring = P.ring_of(h)
        # ...valid once rounded AGAIN: the plan is re-centred and every vertex
        # re-rounded (up to 0.7 mm moved), so a ring valid only by a fraction
        # of a millimetre (a hairline spike, a neck) is invalid by the time
        # validate_plan reads it (bugs-1130 CHAIRS4: T4 s18's yard, 0.3 mm)
        if len(ring) >= 3 and _valid_ring(ring) and \
                Polygon(ring).minimum_clearance >= 0.002:
            return ring
    return None


def _house_tab(solid, aw: tuple, ae: tuple) -> float:
    """How far past the attach line the yard must reach before it is cut out
    of the house again: the deepest bay in the house's own face between the
    two attach points, plus a wall. Capped, because a face that recedes
    fifteen metres is not a bay, it is the other side of the castle."""
    from shapely.geometry import LineString
    y0 = max(aw[1], ae[1])
    top = solid.bounds[3]
    if top <= y0 + 0.1:
        return EXT_N
    x0, x1 = min(aw[0], ae[0]), max(aw[0], ae[0])
    n = max(6, int((x1 - x0) / 1.5))
    deep = 0.0
    for j in range(n + 1):
        x = x0 + (x1 - x0) * j / n
        hit = solid.intersection(LineString([(x, y0 - 0.5), (x, top + 0.5)]))
        if not hit.is_empty:
            deep = max(deep, hit.bounds[1] - y0)
    return min(max(EXT_N, deep + WALL_T + 1.0), TAB_CAP, top - y0 + WALL_T)


def _gate_names(have: set, used: list) -> tuple:
    """A key, a kind and a name for one gatehouse. ``gate_passage`` is a
    RESERVED plan key (assemble.RESERVED_PLAN_KEYS) and a ring house has
    already spent it."""
    for key, kind, name in (("gate_passage", "gate_passage", "Gate Passage"),
                            ("outer_gate", "gate_passage", "Outer Gate"),
                            ("barbican_gate", "mural_passage", "Barbican Gate")):
        if key not in have and key not in used:
            used.append(key)
            return key, kind, name
    raise RuntimeError("no gate key left")


def _build_attached(plan: dict, seed, mode: str, ring_house: bool, n_wards: int) -> bool:
    """A curtain ATTACHED to the house: the house's own outer wall is one
    side of the enclosure and the wall swings round a yard on the side its
    front door is on. Nothing reaches the plan until the whole thing has
    passed the same overlap and reachability checks the free ring does."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    rooms = plan["rooms"]
    have = {r["key"] for r in rooms}
    by_key = {r["key"]: r for r in rooms}
    old_shapes = {r["key"]: G.shape_of(r) for r in rooms}
    z0 = [r for r in rooms if int(r["z"]) == 0]
    standing = [r for r in rooms if int(r["z"]) >= 0]
    if not z0 or not standing:
        return False

    house = unary_union([old_shapes[r["key"]] for r in standing]).buffer(0)
    house0 = unary_union([old_shapes[r["key"]] for r in z0]).buffer(0)
    hb = house.bounds

    side = _attach_side(plan, hb)
    if side != "S":
        _dbg(f"attach face is {side}, not the south one: no ward")
        return False

    # HOW MUCH OF THE HOUSE THE WALL ENVELOPS. A ring house's outer ward
    # hangs off its gate face and nothing else, so it keeps the front pair.
    hw, hl = hb[2] - hb[0], hb[3] - hb[1]
    wrapk = "front" if ring_house else _pick_wrap(seed)
    side_w = _chance(seed, "wrapside", 0.5)
    if hw < ATTACH_FACE_MIN or hl < ATTACH_FACE_MIN:
        wrapk = "front"
    depth1 = YARD_DEPTH[0] + _roll(seed, "w1depth", int(YARD_DEPTH[1] - YARD_DEPTH[0]) + 1)
    if wrapk != "front":
        # a ring round two or three sides grows the plan on both axes, and a
        # bailey past EXTENT_CAP gives the castle grounds nothing else in the
        # realm can stand beside
        n_x = 2 if wrapk == "three" else 1
        cap = min(WRAP_DEPTH_CAP[wrapk], (EXTENT_CAP - 8.0 - hw) / n_x,
                  EXTENT_CAP - 8.0 - hl)
        if cap < WRAP_MIN_DEPTH:
            wrapk = "front"
        else:
            depth1 = min(depth1, cap)
    # and the tier's own proportion cap on top of it: a ward deeper than the
    # keep is wide makes the keep an ornament in its own bailey
    lim = _extent_limit(plan, max(hw, hl))
    if lim:
        n_x = 2 if wrapk == "three" else (1 if wrapk in ("front_flank", "half") else 0)
        spare = WALL_T + GATE_PORCH + max(ATTACH_APOTHEMS)
        cap = min(lim - hl, (lim - hw) / n_x if n_x else 1e9) - spare
        if cap < WRAP_MIN_DEPTH:
            _dbg("no ward in proportion to the house will seat: the free ring instead")
            return False
        depth1 = min(depth1, cap)

    aw, ae = _wrap_anchors(wrapk, side_w, hb, house0)
    if aw is None or ae is None:
        # no real masonry within reach of an anchor: the curtain would spring
        # from thin air (bug inbox 10-21 eve), so the ward is refused
        _dbg("an attach point finds no masonry: no ward")
        return False
    if wrapk == "front":
        if ae[0] - aw[0] < ATTACH_FACE_MIN:
            _dbg("the attach face is too short to anchor a ward")
            return False
    elif math.hypot(ae[0] - aw[0], ae[1] - aw[1]) < ATTACH_FACE_MIN:
        _dbg("the attach face is too short to anchor a ward")
        return False

    a = ATTACH_APOTHEMS[_roll(seed, "apothem", len(ATTACH_APOTHEMS))]
    wall_h = BASE_H + STOREY_H
    new = _New()
    counters = {"tower": 0, "walk": 0, "yard": 0}
    gate_used: list = []

    def lay(*args, **kw):
        """One ward, ALL OR NOTHING. A ward that gives up half way has
        already put towers and walls in ``new``; the retry with one segment
        fewer would then build on top of them, so the draft is wound back to
        exactly where it stood."""
        mark = (len(new.rooms), len(new.doors), len(new.stairs),
                len(new.massing), set(new.shapes), dict(counters), len(gate_used))
        got = None
        try:
            got = _lay(*args, **kw)
        finally:
            if got is None:
                del new.rooms[mark[0]:]
                del new.doors[mark[1]:]
                del new.stairs[mark[2]:]
                del new.massing[mark[3]:]
                for k in [k for k in new.shapes if k not in mark[4]]:
                    new.shapes.pop(k, None)
                counters.clear()
                counters.update(mark[5])
                del gate_used[mark[6]:]
        return got

    def _lay(tag: str, anchor_w, anchor_e, ext: float, depth: float,
             obstacle, court_name: str, skip_anchor_towers: bool,
             shrink: int = 0, wrapk: str = "front"):
        """One ward. Returns its record, or None when it will not seat."""
        sides = 12 if _chance(seed, f"{tag}sides", 0.5) else 8

        def drum(cx, cy, ap):
            poly, _r = G.round_tower(cx, cy, ap, sides=sides)
            return Polygon([(x, y) for x, y in poly])

        enveloping = wrapk != "front"
        if mode == "attached_poly":
            ks = (3, 4, 5)
            k = ks[_roll(seed, f"{tag}segs", 3)]
        else:
            ks = (4, 5, 6, 7)
            k = ks[_roll(seed, f"{tag}segs", 4)]
        k = max(3, k - int(shrink))

        rad = a / math.cos(math.pi / sides)      # the drum's CIRCUMradius: a
        # segment of an arc meets no face of it square, so the apothem the
        # free ring insets by leaves a corner of the polygon in the wall walk
        gate_need = GATE_W + 2.0 * (rad + 0.8)

        # A ward is not a ring of drums. Six 4.6 m towers on a twenty-metre
        # bulge left no band of wall between any two of them and the ward
        # came out with no battlements at all, so the segment count comes
        # DOWN from the roll until a walk fits between the drums.
        want_seg = 2.0 * rad + MIN_WALK + 0.5
        pts = e1 = e2 = None
        spare = None

        if enveloping:
            # THE ENVELOPING RING. There is no chord any more: the wall runs
            # round the house's padded bbox between the two attach points,
            # and every edge of it is an "arc" edge.
            verts = _wrap_points(wrapk, side_w, hb, anchor_w, anchor_e, depth,
                                 mode, seed, tag, int(shrink))
            if verts is None:
                _dbg(f"{tag}: the enveloping ring ({wrapk}) will not close")
                return None
            stub = False
            arc0 = 0
            k = len(verts) - 1
            e2 = (0.0, -1.0)
            m = len(verts)
            _dbg(f"{tag}: {wrapk} ring, {k} runs at {depth:.0f} m")
        else:
            verts = None
        while (not enveloping) and k >= 3:
            for damp in (1.0, 0.5, 0.25, 0.0):
                if mode == "attached_poly" and damp > 0.0:
                    def jit(i, _k=k, _d=damp):
                        dth = ((_roll(seed, f"{tag}jt{i}", 41) - 20) / 20.0) \
                            * (math.pi / _k) * 0.34 * _d
                        reach = 1.0 + ((_roll(seed, f"{tag}jr{i}", 33) - 16) / 100.0) * _d
                        return dth, reach
                else:
                    jit = None
                cand, ce1, ce2 = _arc_points(anchor_w, anchor_e, ext, depth, k, jit)
                if _convex_enough(cand):
                    pts, e1, e2 = cand, ce1, ce2
                    break
            if pts is not None:
                seg = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
                       for i in range(k)]
                # a short segment is ALLOWED — it carries no walk and the drum
                # overlap test drops one of its two towers — but only when no
                # coarser arc will do. What the arc MUST have is one run long
                # enough for a gatehouse.
                if min(seg) >= SEG_FLOOR and max(seg) >= gate_need:
                    if min(seg) >= want_seg:
                        break
                    if spare is None:
                        spare = (pts, e1, e2, k)
            pts = None
            k -= 1
        if not enveloping:
            if pts is None and spare is not None:
                pts, e1, e2, k = spare
            if pts is None:
                _dbg(f"{tag}: no convex arc of {depth:.0f} m over "
                     f"{math.hypot(anchor_e[0] - anchor_w[0], anchor_e[1] - anchor_w[1]) + 2 * ext:.0f} m "
                     f"seats a gatehouse")
                return None

            stub = ext > 0.05
            verts = ([anchor_w] if stub else []) + list(pts) + ([anchor_e] if stub else [])
            arc0 = 1 if stub else 0             # first ARC edge index
            m = len(verts)
        eu, en, elen = [], [], []
        for i in range(m - 1):
            A_, B_ = verts[i], verts[i + 1]
            dx, dy = B_[0] - A_[0], B_[1] - A_[1]
            L = math.hypot(dx, dy)
            if L < 0.05:
                return None
            eu.append((dx / L, dy / L))
            en.append((-dy / L, dx / L))        # CCW: the left normal points inward
            elen.append(L)

        if enveloping:
            # an L or a U has no one bulge to measure from: the house's own
            # middle is what every drum on the ring faces away from
            wx, wy = (hb[0] + hb[2]) / 2.0, (hb[1] + hb[3]) / 2.0
        else:
            wx = (anchor_w[0] + anchor_e[0]) / 2.0 + e2[0] * depth * 0.5
            wy = (anchor_w[1] + anchor_e[1]) / 2.0 + e2[1] * depth * 0.5

        # --- the towers, one per joint, the attach points included ----------
        kept: list = []          # (stem, shape)
        ghosts: list = []        # drums this ward does NOT build but must clear
        for i in range(m):
            if skip_anchor_towers and (i == 0 or i == m - 1):
                # the ward inside this one already has a drum on that point;
                # keep its ground clear all the same, or this ward's walk
                # would be laid straight through the neighbour's tower room
                ghosts.append(Polygon(G.round_tower(verts[i][0], verts[i][1],
                                                    rad + 0.8, sides=8)[0]))
                continue
            if i == 0:
                nvec = en[0]
            elif i == m - 1:
                nvec = en[m - 2]
            else:
                na, nb = en[i - 1], en[i]
                dot = na[0] * nb[0] + na[1] * nb[1]
                if dot <= -0.98:
                    continue
                nvec = ((na[0] + nb[0]) / (1.0 + dot), (na[1] + nb[1]) / (1.0 + dot))
            cx = verts[i][0] + WALL_T / 2 * nvec[0]
            cy = verts[i][1] + WALL_T / 2 * nvec[1]
            made = None
            for ap in (a, a * 0.8):
                whole = drum(cx, cy, ap)
                # THE ATTACH TOWER STRADDLES THE HOUSE CORNER: what is left of
                # the drum once the house is taken out of it is the room, so
                # it can never overlap masonry that is already standing.
                cut = P.largest(whole.difference(obstacle).buffer(0))
                if cut.is_empty or cut.geom_type != "Polygon":
                    continue
                if cut.area < 0.42 * whole.area:
                    continue
                if any(cut.intersection(s).area > 0.05 for _st, s in kept):
                    continue
                made = (cut, ap)
                break
            if made is None:
                continue                        # the wall simply meets the house
            cut, ap = made
            stem = f"{tag}t{i}"
            if any(f"{stem}_{z}" in have or f"{stem}_room_{z}" in have for z in (0, 1)):
                return None
            counters["tower"] += 1
            ordw = ORDINALS[(counters["tower"] - 1) % len(ORDINALS)]
            letter = _outer_letter(cut.centroid.x, cut.centroid.y, wx, wy)
            split = P.split_tower(cut, cell=STAIR_CELL, prefer=(wx, wy))
            if split is None:
                rect = P.inscribed_box(cut)
                if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                    counters["tower"] -= 1
                    continue
                ring = _room_ring(cut)
                if ring is None:
                    counters["tower"] -= 1
                    continue
                for z in (0, 1):
                    new.room(f"{stem}_{z}", f"{ordw} Stair Turret", z, rect, "stairs",
                             windows="outer", outer=letter, poly=ring)
            else:
                if not _valid_ring(split["chamber_poly"]):
                    counters["tower"] -= 1
                    continue
                ok_pair = True
                for z in (0, 1):
                    new.room(f"{stem}_{z}", f"{ordw} Tower Stair", z, split["stair_rect"],
                             "stairs", windows="outer", outer=letter)
                    nm = f"{ordw} Tower Lodging" if z == 0 else f"{ordw} Upper Tower Room"
                    new.room(f"{stem}_room_{z}", nm, z, split["chamber_rect"], "lodging",
                             windows="outer", outer=letter, poly=split["chamber_poly"],
                             reserved=True, privacy=3)
                    if not new.door(f"{stem}_{z}", f"{stem}_room_{z}"):
                        ok_pair = False
                if not ok_pair:
                    _dbg(f"{stem}: stair and chamber share no wall")
                    return None
            new.stairs.append([f"{stem}_0", f"{stem}_1"])
            new.box("tower", cut.bounds, BASE_H + STOREY_H + 2.5, "merlons", "cyl")
            kept.append((stem, cut))

        def standing(extra=(), pad: float = 0.12):
            g = unary_union([obstacle] + ghosts + [s for _st, s in kept] + list(extra))
            return g.buffer(pad) if pad else g.buffer(0)

        blockers = standing()

        # --- the gatehouse --------------------------------------------------
        arc_edges = list(range(arc0, arc0 + k))
        if enveloping:
            # THE GATE STAYS ON THE RUN IN FRONT. However much of the house
            # the wall has enveloped, the approach is still from the south.
            far = max(arc_edges, key=lambda i: (round(en[i][1], 2), elen[i]))
        else:
            far = max(arc_edges, key=lambda i: (
                (verts[i][0] + verts[i + 1][0]) / 2.0 - anchor_w[0]) * e2[0] +
                ((verts[i][1] + verts[i + 1][1]) / 2.0 - anchor_w[1]) * e2[1])
        order = [far]
        if _chance(seed, f"{tag}gside", GATE_SIDE_P):
            # en is the INWARD normal, so the outward face's southerly
            # component is en[i][1]: a gate must never end up facing north
            flanks = [i for i in arc_edges if i != far and en[i][1] >= 0.18]
            if flanks:
                order = [flanks[_roll(seed, f"{tag}gwhich", len(flanks))], far]
        # then any other run that is long enough and does not face north: the
        # arc is guaranteed to hold ONE gatehouse, not to hold it in the
        # middle, and a castle with no gate is no castle
        order += sorted((i for i in arc_edges if i not in order and en[i][1] >= -0.05),
                        key=lambda i: -elen[i])
        gate = None
        for gi in order:
            runs0 = _free_runs(verts[gi], eu[gi], en[gi], elen[gi], blockers,
                               GATE_W + 1.2)
            if not runs0:
                continue
            t_lo, t_hi = max(runs0, key=lambda r: r[1] - r[0])
            wide = (t_hi - t_lo) >= GATE_W + 4.0 * rad + 2.0
            slack = (t_hi - t_lo) - (GATE_W + (4.0 * rad if wide else 0.0) + 1.2)
            off = ((_roll(seed, f"{tag}gdx", 9) - 4) / 4.0) * min(slack, 6.0) / 2.0
            gate = (gi, (t_lo + t_hi) / 2.0 + off, wide)
            break
        if gate is None:
            _dbg(f"{tag}: no segment will take a gatehouse")
            return None
        gi, gt, wide = gate
        u, nv = eu[gi], en[gi]
        base = verts[gi]
        gate_key, gate_kind, gate_name = _gate_names(have, gate_used)
        gate_role = "outer_gate" if gate_key == "outer_gate" else None
        gcx = base[0] + u[0] * gt
        gcy = base[1] + u[1] * gt
        org = (gcx - u[0] * GATE_W / 2 - nv[0] * GATE_PORCH,
               gcy - u[1] * GATE_W / 2 - nv[1] * GATE_PORCH)
        st = Strip(key=gate_key, origin=org, axis=u, depth=GATE_PORCH + WALL_T,
                   run=(0.0, GATE_W))
        f = st.room_fields(0.0, 0.0, GATE_W, GATE_PORCH + WALL_T)
        new.room(gate_key, gate_name, 0, f["rect"], gate_kind, windows="none",
                 outer=_outer_letter(gcx - nv[0], gcy - nv[1], wx, wy),
                 yaw=f.get("yaw"), pivot=f.get("pivot"), role=gate_role)
        _chain_boxes(new, "gate", base, u, nv, gt - GATE_W / 2 - 0.2,
                     gt + GATE_W / 2 + 0.2, -GATE_PORCH - 0.2, WALL_T + 0.2,
                     wall_h + 1.8, "merlons")
        ent_pt = (gcx - nv[0] * GATE_PORCH, gcy - nv[1] * GATE_PORCH)
        gate_block = [(gt - GATE_W / 2, gt + GATE_W / 2)]

        if wide:
            # room enough for drums of its own; otherwise the joint towers at
            # the segment's ends ARE the gatehouse's twin drums
            for q, sgn in enumerate((-1, 1)):
                off_u = sgn * (GATE_W / 2 + rad + 0.15)
                dc = (gcx + u[0] * off_u + nv[0] * WALL_T / 2,
                      gcy + u[1] * off_u + nv[1] * WALL_T / 2)
                shp = P.largest(drum(dc[0], dc[1], a).difference(obstacle).buffer(0))
                if shp.is_empty or shp.geom_type != "Polygon":
                    continue
                if any(shp.intersection(s).area > 0.05 for _st, s in kept):
                    continue
                stem = f"{tag}g{q}"
                if any(f"{stem}_{z}" in have for z in (0, 1)):
                    return None
                counters["tower"] += 1
                ordw = ORDINALS[(counters["tower"] - 1) % len(ORDINALS)]
                letter = _outer_letter(shp.centroid.x, shp.centroid.y, wx, wy)
                split = P.split_tower(shp, cell=STAIR_CELL, prefer=(wx, wy))
                if split is None:
                    rect = P.inscribed_box(shp)
                    if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                        counters["tower"] -= 1
                        continue
                    ring = _room_ring(shp)
                    if ring is None:
                        counters["tower"] -= 1
                        continue
                    for z in (0, 1):
                        new.room(f"{stem}_{z}", f"{ordw} Gate Turret", z, rect, "stairs",
                                 windows="outer", outer=letter, poly=ring)
                else:
                    if not _valid_ring(split["chamber_poly"]):
                        counters["tower"] -= 1
                        continue
                    for z in (0, 1):
                        new.room(f"{stem}_{z}", f"{ordw} Gate Stair", z,
                                 split["stair_rect"], "stairs", windows="outer",
                                 outer=letter)
                        nm = (f"{ordw} Guard Chamber" if z == 0
                              else f"{ordw} Upper Guard Chamber")
                        new.room(f"{stem}_room_{z}", nm, z, split["chamber_rect"],
                                 "guard_room", windows="outer", outer=letter,
                                 poly=split["chamber_poly"])
                        if not new.door(f"{stem}_{z}", f"{stem}_room_{z}"):
                            return None
                new.stairs.append([f"{stem}_0", f"{stem}_1"])
                new.box("tower", shp.bounds, BASE_H + STOREY_H + 2.5, "merlons", "cyl")
                kept.append((stem, shp))
                new.door(f"{stem}_0", gate_key) or new.door(f"{stem}_room_0", gate_key)
            gate_block = [(gt - GATE_W / 2 - 2 * rad - 0.3,
                           gt + GATE_W / 2 + 2 * rad + 0.3)]
        else:
            for stem, _s in kept:
                new.door(stem + "_0", gate_key) or new.door(stem + "_room_0", gate_key)

        breaks = {gi: [(gate_block[0][0], gate_block[0][1])]}

        # --- a postern on the back run (the three-sided ward only) ----------
        # The wall has come round both flanks; the servants' way out of the
        # yard is a 1.6 m sally port in the run that faces away from the
        # gate. It is never the plan's entrance.
        post_key = None
        if enveloping and wrapk == "three" and _chance(seed, f"{tag}postern", POSTERN_P):
            blk = standing([new.shapes[gate_key]])
            for pi in sorted((i for i in arc_edges if en[i][1] <= -0.18),
                             key=lambda i: -elen[i]):
                runs1 = _free_runs(verts[pi], eu[pi], en[pi], elen[pi], blk,
                                   POSTERN_W + 1.6)
                if not runs1:
                    continue
                p_lo, p_hi = max(runs1, key=lambda r: r[1] - r[0])
                pt_ = (p_lo + p_hi) / 2.0
                pk = f"{tag}postern"
                if pk in have:
                    break
                u2, nv2 = eu[pi], en[pi]
                b2 = verts[pi]
                pcx, pcy = b2[0] + u2[0] * pt_, b2[1] + u2[1] * pt_
                org2 = (pcx - u2[0] * POSTERN_W / 2 - nv2[0] * 0.6,
                        pcy - u2[1] * POSTERN_W / 2 - nv2[1] * 0.6)
                st2 = Strip(key=pk, origin=org2, axis=u2, depth=0.6 + WALL_T,
                            run=(0.0, POSTERN_W))
                f2 = st2.room_fields(0.0, 0.0, POSTERN_W, 0.6 + WALL_T)
                new.room(pk, "Postern", 0, f2["rect"], "mural_passage", windows="none",
                         outer=_outer_letter(pcx - nv2[0], pcy - nv2[1], wx, wy),
                         yaw=f2.get("yaw"), pivot=f2.get("pivot"))
                _chain_boxes(new, "gate", b2, u2, nv2, pt_ - POSTERN_W / 2 - 0.2,
                             pt_ + POSTERN_W / 2 + 0.2, -0.2, WALL_T + 0.2,
                             wall_h, "merlons")
                post_key = pk
                breaks.setdefault(pi, []).append((pt_ - POSTERN_W / 2,
                                                  pt_ + POSTERN_W / 2))
                break

        # --- the wall, and a walk on top of every run ------------------------
        walks: list = []
        # NO WALL THROUGH A ROOM (bug inbox 10-21 eve): _audit_and_commit audits
        # room shapes, never the massing, so a wrap whose wall band crosses the
        # ground-floor house would silently carve a gap in the masonry below.
        # Such a candidate is refused here and the caller retries smaller.
        # The attach joints are exempt: the wall springs from masonry, so the
        # wedge of its first and last band at the house corner is the joint.
        from shapely.geometry import Point
        house_in = house.buffer(-0.25).difference(
            Point(verts[0]).buffer(3.0 * WALL_T).union(Point(verts[-1]).buffer(3.0 * WALL_T)))
        for i in range(m - 1):
            if _wall_band(verts[i], eu[i], en[i], 0.0, elen[i]).intersection(house_in).area > 0.5:
                _dbg(f"{tag}: edge {i} of the wall crosses the house")
                return None
        house_in2 = house.buffer(-0.05)
        gate_shapes = [new.shapes[gate_key]] + ([new.shapes[post_key]] if post_key else [])
        walled = standing(gate_shapes, pad=0.0)
        for i in range(m - 1):
            u_, nv_, L = eu[i], en[i], elen[i]
            # two bands meeting at a convex joint overlap in the wedge inside
            # it, so each walk laid is itself a blocker for the next edge
            for g in _free_bands(verts[i], u_, nv_, L, walled, MIN_WALK):
                ring = _room_ring(g)
                if ring is None:
                    continue
                rect = P.inscribed_box(g, clear=0.02)
                if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.25:
                    continue
                counters["walk"] += 1
                key = f"{tag}walk{counters['walk']}"
                if key in have:
                    return None
                c = g.centroid
                new.room(key, f"{ORDINALS[(counters['walk'] - 1) % len(ORDINALS)]} "
                         f"Wall Walk", 1, rect, "battlements", windows="none",
                         outer=_outer_letter(c.x, c.y, wx, wy), poly=ring)
                walks.append(key)
                walled = unary_union([walled, new.shapes[key]])
            # the MASONRY runs the whole edge whatever the walk does — a range
            # has no gaps and neither has a curtain; only the gate breaks it
            mass = [(0.0, L)]
            for (g0, g1) in sorted(breaks.get(i, [])):
                cut_ = []
                for (s0, s1) in mass:
                    cut_.append((s0, min(s1, max(s0, g0))))
                    cut_.append((max(s0, min(s1, g1)), s1))
                mass = [(p, q) for p, q in cut_ if q - p > 0.05]
            # and the masonry never reaches into a ground-floor room: trim any
            # stretch of the band that lies inside the house (bug inbox 10-21 eve)
            hit = _wall_band(verts[i], u_, nv_, 0.0, L).intersection(house_in2)
            if not hit.is_empty and hit.area > 1e-4:
                hb_ = hit.bounds
                ts = [(px - verts[i][0]) * u_[0] + (py - verts[i][1]) * u_[1]
                      for px in (hb_[0], hb_[2]) for py in (hb_[1], hb_[3])]
                t0_, t1_ = min(ts), max(ts)
                mass = [(p, q) for (s0, s1) in mass
                        for (p, q) in ((s0, min(s1, t0_)), (max(s0, t1_), s1))
                        if q - p > 0.05]
            for (s0, s1) in mass:
                _chain_boxes(new, "wall", verts[i], u_, nv_, s0, s1,
                             0.0, WALL_T, wall_h, "merlons")

        # --- the yard --------------------------------------------------------
        # The yard reaches INTO the house and is then cut back out of it, so
        # it ends flush against real masonry and a door will fit. How far in
        # is not a constant: an H-plan's front door stands seven metres back
        # from the corners its curtain springs from, and a fixed 3.5 m tab
        # stopped short of the whole recess — the ward then shared no wall
        # with the house at all and was refused.
        if enveloping:
            # the ring closes on the HOUSE'S OWN MIDDLE: every strip the wall
            # has enveloped is inside the fan, and the house is cut back out
            # of it below, so each yard ends flush against real masonry
            shell = list(verts) + [((hb[0] + hb[2]) / 2.0, (hb[1] + hb[3]) / 2.0)]
        else:
            north = (-e2[0], -e2[1])
            tab = _house_tab(obstacle, anchor_w, anchor_e)
            shell = ([(anchor_w[0] + north[0] * tab, anchor_w[1] + north[1] * tab)]
                     + verts
                     + [(anchor_e[0] + north[0] * tab, anchor_e[1] + north[1] * tab)])
        inner = Polygon(shell).buffer(-WALL_T, join_style=2, mitre_limit=8.0)
        if inner.is_empty:
            return None
        eat = [obstacle] + [s for _st, s in kept] + gate_shapes
        region = inner.difference(unary_union(eat).buffer(0)).buffer(0)
        pieces = []
        raw = ([region] if region.geom_type == "Polygon"
               else [g for g in getattr(region, "geoms", []) if g.geom_type == "Polygon"])
        # A ward is what the CURTAIN encloses. A pocket the tab opened up
        # behind or beside the house is not the yard however large it is, so
        # only the ground that reaches the wall itself is kept.
        from shapely.geometry import LineString
        arc_line = LineString(verts)
        for g in raw:
            if g.area < YARD_MIN_AREA or g.distance(arc_line) > WALL_T + 0.6:
                continue
            # THE NAV CAP IS ON BOTH AXES, and the cut is a STRAIGHT north-south
            # or east-west line: the free ring's diagonal wedges read to the
            # user as walls across his bailey.
            for g0 in P.cap_pieces(g, 0, cap=COURT_CAP):
                pieces.extend(P.cap_pieces(g0, 1, cap=COURT_CAP))
        _dbg(f"{tag}: region {region.geom_type} area {region.area:.0f} -> "
             f"{len(pieces)} pieces "
             f"{[(round(g.area), len(g.interiors)) for g in pieces]}")
        pieces = [g for g in pieces if not g.interiors and g.area >= YARD_MIN_AREA]
        yards, yard_poly = [], {}
        for g in pieces:
            rect = P.inscribed_box(g, clear=0.05)
            if rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                _dbg(f"{tag}: a yard of {g.area:.0f} m2 has no furnishing rect")
                continue
            ring = _room_ring(g)
            if ring is None:
                _dbg(f"{tag}: a yard of {g.area:.0f} m2 has no readable ring")
                continue
            poly = _unambiguous(ring)
            counters["yard"] += 1
            key = f"{tag}yard{counters['yard']}"
            if key in have:
                return None
            # the ordinal counts within THIS ward: a second ward's first yard
            # is its First, not the castle's third
            nm = (court_name if len(pieces) == 1
                  else f"{ORDINALS[len(yards) % len(ORDINALS)]} {court_name}")
            new.room(key, nm, 0, rect, "inner_court", windows="none", outer="S", poly=poly)
            yard_poly[key] = poly
            yards.append(key)
        if not yards:
            _dbg(f"{tag}: the ward left no yard")
            return None

        for x in range(len(yards)):
            for y in range(x + 1, len(yards)):
                new.door(yards[x], yards[y])
        for y in yards:
            new.door(y, gate_key)
            if post_key:
                new.door(y, post_key)
        return {"tag": tag, "verts": verts, "yards": yards, "yard_poly": yard_poly,
                "towers": kept, "walks": walks, "gate": gate_key, "ent": ent_pt,
                "solid": Polygon(shell).buffer(0), "k": k, "depth": depth,
                "sides": sides, "gate_wide": wide}

    # --- ward one, then (when it was rolled) ward two ------------------------
    if wrapk == "front":
        chord = ae[0] - aw[0]
        # A WARD IS NOT A FUNNEL. A tower keep's south face is thirteen metres
        # and a 25 m bulge off it came out a long throat with a gate at the end
        # of it. The attach points are pushed out along the face line until the
        # ward is about as wide as it is deep (the gap between the corner and
        # the attach point is walled as a stub), and what is left of the depth
        # is capped to the width. A house with a face to spare is untouched.
        ext1 = min(max(0.0, (max(MIN_CHORD, 1.15 * depth1) - chord) / 2.0),
                   0.5 * chord, 12.0)
        depth1 = min(depth1, 1.05 * (chord + 2.0 * ext1))
    else:
        # the enveloping ring springs from the attach points themselves: no
        # stub, and the depth IS the width of the strip round the house
        ext1 = 0.0
    court1 = ("Inner Ward" if n_wards > 1
              else "Outer Ward" if ring_house else "Outer Court")
    w1 = None
    for shrink in (0, 1, 2):
        w1 = lay("cwa1_", aw, ae, ext1, depth1, house, court1, False, shrink, wrapk)
        if w1 is not None:
            break
    if w1 is None:
        return False
    wards = [w1]
    if n_wards > 1:
        ext2 = WARD2_EXT[0] + _roll(seed, "w2ext", int(WARD2_EXT[1] - WARD2_EXT[0]) + 1)
        depth2 = depth1 + WARD2_DEEPER + _roll(seed, "w2depth", 9)
        if wrapk != "front":
            # a second enveloping ring outside the first, on the same anchors
            ext2 = 0.0
            n_x = 2 if wrapk == "three" else 1
            if depth2 > min((EXTENT_CAP - 8.0 - hw) / n_x, EXTENT_CAP - 8.0 - hl):
                return False
        a_w = w1["verts"][0]
        a_e = w1["verts"][-1]
        obst2 = unary_union([house, w1["solid"]]
                            + [s for _st, s in w1["towers"]]
                            + [new.shapes[w1["gate"]]]).buffer(0)
        w2 = None
        for shrink in (0, 1, 2):
            w2 = lay("cwa2_", a_w, a_e, ext2, depth2, obst2, "Outer Ward", True,
                     shrink, wrapk)
            if w2 is not None:
                break
        if w2 is None:
            return False
        wards.append(w2)

    # every yard opens onto every tower and gate it touches, and the walks
    # onto the towers they die into
    all_towers = [(st, s) for w in wards for st, s in w["towers"]]
    for w in wards:
        for y in w["yards"]:
            for stem, _s in all_towers:
                new.door(y, f"{stem}_0")
                new.door(y, f"{stem}_room_0")
            for other in wards:
                if other is not w:
                    new.door(y, other["gate"])
        for key in w["walks"]:
            for stem, _s in all_towers:
                new.door(key, f"{stem}_1")
                new.door(key, f"{stem}_room_1")
    # AND a tower that straddles a house corner opens INTO the house. Without
    # this an attach drum whose only yard neighbour was pinched off is
    # unreachable, and an unreachable stair is not a yard: it cannot be
    # pruned, so the whole ward would be refused over one tower.
    reach_house = house.buffer(0.15)
    for stem, shp in all_towers:
        if not shp.intersects(reach_house):
            continue
        for r in z0:
            if P.straight_span(old_shapes[r["key"]], new.shapes[f"{stem}_0"]) >= 0.9:
                new.doors.append((f"{stem}_0", r["key"]))
                break
            ck = f"{stem}_room_0"
            if ck in new.shapes and P.straight_span(old_shapes[r["key"]],
                                                    new.shapes[ck]) >= 0.9:
                new.doors.append((ck, r["key"]))
                break
    # towers that touch each other (a short segment dies between two drums)
    for x in range(len(all_towers)):
        for y in range(x + 1, len(all_towers)):
            sx, sy = all_towers[x][0], all_towers[y][0]
            new.door(f"{sx}_0", f"{sy}_0") or new.door(f"{sx}_room_0", f"{sy}_room_0")

    # the house: its old front door, and anything that already opened onto a
    # court, now open onto the ward instead
    old_ent_key = plan["entrance"]["room"]
    court_keys = {r["key"] for r in rooms if r["kind"] in COURT_KINDS}
    outward = {old_ent_key}
    for d in plan["doors"]:
        if d["a"] in court_keys:
            outward.add(d["b"])
        if d["b"] in court_keys:
            outward.add(d["a"])
    joined = 0
    for k_ in sorted(outward):
        r = by_key.get(k_)
        if r is None or int(r["z"]) != 0:
            continue
        for y in w1["yards"]:
            if P.straight_span(old_shapes[k_], new.shapes[y]) >= 0.9:
                new.doors.append((y, k_))
                joined += 1
    if joined == 0:
        best = None
        for r in z0:
            for y in w1["yards"]:
                s = P.straight_span(old_shapes[r["key"]], new.shapes[y])
                if s >= 0.9 and (best is None or s > best[0]):
                    best = (s, y, r["key"])
        if best is None:
            _dbg("the ward shares no wall with the house")
            return False
        new.doors.append((best[1], best[2]))

    # BEFORE anything is committed: the grounds are 2.2x the plan extent
    # (assemble.GROUNDS_FACTOR), so a ward that pushes the plan past the cap
    # gives the castle a bailey nothing else in the realm can stand beside.
    bb = G.bbox([list(s.bounds) for s in old_shapes.values()]
                + [list(s.bounds) for s in new.shapes.values()])
    if bb and max(bb[2] - bb[0], bb[3] - bb[1]) > EXTENT_CAP:
        _dbg(f"the ward outgrew its grounds: {bb[2] - bb[0]:.0f}x{bb[3] - bb[1]:.0f} m")
        return False

    outer_gate = wards[-1]["gate"]
    if not _audit_and_commit(plan, new, old_shapes, outer_gate):
        return False

    plan["entrance"] = {"room": outer_gate, "x": round(wards[-1]["ent"][0], 3),
                        "y": round(wards[-1]["ent"][1], 3), "kind": "portal"}
    plan["storeys"] = max(int(plan.get("storeys") or 1), 2)
    plan.setdefault("style", {})["curtain"] = {
        "mode": mode,
        "attach_side": side,
        "wrap": wrapk if wrapk == "front" else f"{wrapk}_{'w' if side_w else 'e'}",
        "wards": len(wards),
        "sides": sum(w["k"] for w in wards),
        "shape": "half_ellipse" if mode == "attached_d" else "polygon",
        "towers": sum(len(w["towers"]) for w in wards),
        "tower_shape": f"{wards[0]['sides']}-gon",
        "apothem": a,
        "thickness": WALL_T,
        "wall_h": wall_h,
        "yards": sum(len(w["yards"]) for w in wards),
        "depth": [w["depth"] for w in wards],
        "ring_house": bool(ring_house),
    }
    return True


def _audit_and_commit(plan: dict, new: "_New", old_shapes: dict, start: str) -> bool:
    """The free ring's own checks, on an attached ward: no key collides, no
    two rooms on a storey overlap, and everything is reachable from the
    outermost gate. A yard the house pinched off or a walk whose towers both
    failed is dropped; anything else unreachable IS a bug and the whole ward
    is refused."""
    rooms = plan["rooms"]
    all_shapes = dict(old_shapes)
    for k, s in new.shapes.items():
        if k in all_shapes:
            _dbg(f"key {k} is already taken")
            return False
        all_shapes[k] = s
    z_of = {r["key"]: int(r["z"]) for r in rooms}
    z_of.update({r["key"]: int(r["z"]) for r in new.rooms})
    for nr in new.rooms:
        sa = new.shapes[nr["key"]]
        ba = sa.bounds
        for other, sb in all_shapes.items():
            if other == nr["key"] or z_of[other] != nr["z"]:
                continue
            bb = sb.bounds
            if ba[2] <= bb[0] + 1e-9 or bb[2] <= ba[0] + 1e-9 \
                    or ba[3] <= bb[1] + 1e-9 or bb[3] <= ba[1] + 1e-9:
                continue
            try:
                hit = sa.intersection(sb).area
            except Exception:
                hit = sa.buffer(0).intersection(sb.buffer(0)).area
            if hit > 0.05:
                _dbg(f"overlap {nr['key']}/{other} z{nr['z']}")
                return False

    kind_of = {r["key"]: r["kind"] for r in new.rooms}
    yard_keys = [r["key"] for r in new.rooms if r["kind"] == "inner_court"]

    def reach() -> set:
        adj: dict[str, set] = {k: set() for k in all_shapes}
        for d in plan["doors"]:
            if d["a"] in adj and d["b"] in adj:
                adj[d["a"]].add(d["b"])
                adj[d["b"]].add(d["a"])
        for pair in list(plan.get("stairs", [])) + new.stairs:
            if pair[0] in adj and pair[1] in adj:
                adj[pair[0]].add(pair[1])
                adj[pair[1]].add(pair[0])
        for x, y in new.doors:
            if x in adj and y in adj:
                adj[x].add(y)
                adj[y].add(x)
        seen, frontier = set(), [start]
        while frontier:
            k = frontier.pop()
            if k in seen:
                continue
            seen.add(k)
            frontier.extend(adj[k] - seen)
        return seen

    for _ in range(4):
        lost = set(all_shapes) - reach()
        if not lost:
            break
        # A YARD the house pinched off, a walk whose towers both failed, or a
        # WHOLE TOWER the wall left stranded is dropped rather than losing
        # the ward: its masonry still stands in the massing, so the curtain
        # reads unbroken. A gate or a room of the house is another matter —
        # that is the ward's own bug.
        if any(kind_of.get(k) not in PRUNABLE for k in lost):
            _dbg(f"unreachable from the gate: {sorted(lost)[:6]}")
            return False
        new.rooms = [r for r in new.rooms if r["key"] not in lost]
        new.doors = [(x, y) for x, y in new.doors if x not in lost and y not in lost]
        for k in lost:
            new.shapes.pop(k, None)
            all_shapes.pop(k, None)
        yard_keys = [y for y in yard_keys if y not in lost]
    else:
        _dbg("could not prune the ward to one reachable piece")
        return False
    if not yard_keys:
        _dbg("every yard was pinched off")
        return False

    # A COPY of each yard's ring, never the room's own list: ``mirror_x_plan``
    # and ``centre_plan`` walk the rooms and the courts separately, so one
    # shared list would be shifted twice and the court would slide off the yard.
    poly_of = {r["key"]: [[p[0], p[1]] for p in (r.get("poly") or [])]
               for r in new.rooms}
    plan["rooms"].extend(new.rooms)
    for x, y in new.doors:
        plan["doors"].append({"a": x, "b": y, "x": 0.0, "y": 0.0,
                              "locked": False, "lock_dc": 0, "kind": "door"})
    plan.setdefault("stairs", []).extend(
        p for p in new.stairs if p[0] in all_shapes and p[1] in all_shapes)
    plan.setdefault("courts", []).extend(poly_of[y] for y in yard_keys if poly_of.get(y))
    plan.setdefault("massing", []).extend(new.massing)
    return True


# -----------------------------------------------------------------------------
# THE CURTAIN ON ITS GROUND (P4c C3, PLAN_P4C D-c): the outline is fitted to the
# site's buildable ground round the house (castle_site's reading); the house
# itself never turns (A6). Irregular is the norm: a rectangle only on flat
# ground by a rare roll. On a scarp, ridge or spur the ward runs long and thin
# along the crest. The gate faces the reading's gate side; a joined castle's
# curtain passes through the town's junctions (A9) and keeps to its
# reservation otherwise (U1). Rolls are crcs of the plan seed, as above.
# -----------------------------------------------------------------------------
SITE_RECT_P = 0.125         # p a castle on flat ground keeps a regular rectangle (about 1 in 8)
SITE_RUN_SPLIT = 40.0       # a run longer than this takes a mural drum at its middle
SITE_ANGLES = (80.0, 245.0)  # interior angles a joint drum can stand at
SITE_CLEAR = WALL_T + 5.0   # the house keeps this far inside the outline (legacy margin floor 5 m)
DOOR_SLACK = 0.6            # the served shell's grown facade may carry the door this much past the plan's massing
DROP_KINDS = ("scarp", "ridge", "spur")
# (PLAN_CT2 C2; the user on castle_town3 ct05 "too many towers on the walls ... just doesn't quite look proportional",
# ct11 "some very close together towers again": the tidied ring kept a drum on every 12 m joint) a crown_rule >= 2
# curtain spaces its flanking drums as a real one: no two closer than TOWER_GAP along the ring (the gatehouse's own pair
# apart), a joint sharper than CORNER_DEG keeps its drum unless two such corners merge into one (down to MERGE_DEG), a
# softer joint on a run under TOWER_TYP goes, long runs split in bays of about TOWER_BAY, the gate prefers a run long
# enough to keep its pair TOWER_GAP off the corners. Drums never grow: a small house's are capped (APOTHEM_CAP, by tier).
TOWER_GAP = 20.0
CORNER_DEG = 120.0
MERGE_DEG = 65.0
TOWER_TYP = 28.0
TOWER_BAY = 34.0
COURT_KEEP = 0.95
APOTHEM_CAP = {1: 3.6, 2: 3.9}
# (CT-G; the user 11-17 on 330615e5: "the walls need to be a bit further out ... very squashed") a rule-2 ward holds its
# house AND its court: castle_grounds' template lots that keep to the ward (Stables 11x6, Barracks 13x7, Smithy 8x6,
# Chapel 7x11, the Courtyard Well 3x3 - kennels, storehouse and gardens may stand outside), each with its 1.2 m
# clearance and door stand (1.8 m), half again for the gate's way and the corners lots cannot use
COURT_LOTS = ((11.0, 6.0), (13.0, 7.0), (8.0, 6.0), (7.0, 11.0), (3.0, 3.0))
COURT_NEED_M2 = 1.5 * sum((w + 2.4) * (l + 2.4 + 1.8) for w, l in COURT_LOTS)
COURT_GROW = (1.1, 1.2, 1.35, 1.5, 1.7, 1.9, 2.1, 2.4)


def crown_holds(jt: dict, house) -> bool:
    """(review B2) Whether an unwalled keep or a ring house on its crown (assemble) may stand with its footprint `house`
    where it is: for a castle joined to a town that is not fitted round it (no `fit`: a fitted town is drawn round the
    castle as it stands), wholly inside its reserved square - never on the town's plots. (The reviewer's 'house and
    clearance on the buildable ground' is not asked: the crowned reading's buildable is the crown's own plateau, and
    FIT-1a's keeps stand benched over its edge by design - held even to 80% on the dry, gentle, rock-free lot_ground, 12
    of 55 fixture castles kept their crown against 34, and e27830ef, the approved reference, fell back at 24%.)"""
    from shapely.geometry import Polygon
    res = jt.get("reserved") or []
    return bool(jt.get("fit")) or len(res) < 3 or Polygon(res).buffer(0.5).contains(house)


def _site_ring(plan: dict, seed, site: dict, reserved: bool = False, grow: float = 0.0) -> dict | None:
    """The outline for ``plan`` on ``site`` (castle_site.site, without its hf): {ring (CCW,
    the PRE-WRAP plan frame), gate (a plan point on the gate run), shape, house (the house
    centre in the grounds), outline (grounds frame)}, or None. The grounds frame is the
    plan frame shifted by the grounds' centre (castle_grounds: keep lot at (c, c)); the plan's
    pending mirror is applied in reverse. A walled plan is centred on its whole bbox by
    assemble.finish, so the house is placed where that centring will put it (`reserved`, an
    unwalled keep's would-be curtain, keeps the house itself at the centre)."""
    from shapely.geometry import MultiPoint, Point, Polygon, box as sbox
    from shapely.geometry.polygon import orient

    rd = site.get("reading") or {}
    if not rd.get("buildable"):
        return None
    S = float(site["grounds_size"])
    C = (S / 2.0, S / 2.0)
    hb = G.bbox(list(G.shape_of(r).bounds) for r in plan["rooms"] if int(r["z"]) >= 0)
    if hb is None:
        return None
    hc = ((hb[0] + hb[2]) / 2.0, (hb[1] + hb[3]) / 2.0)
    hw, hl = hb[2] - hb[0], hb[3] - hb[1]
    sx = -1.0 if plan.get("_mirror") else 1.0
    a = APOTHEMS[_roll(seed, "apothem", len(APOTHEMS))]
    r2 = int((site.get("setting") or {}).get("crown_rule") or 0) >= 2        # (C2: towers spaced, never enlarged)
    if r2:
        a = min(a, APOTHEM_CAP.get(int(plan.get("tier") or 1), a))
    need = GATE_W + 6.5 * a + 6.0            # a run that seats the gatehouse and its drums
    kind = rd.get("kind") or "flat"
    gb = math.radians(float(rd.get("gate_deg") or 0.0))
    g = (math.sin(gb), -math.cos(gb))         # compass -> grounds (x east, z south)
    ab = math.radians(float(rd.get("axis_deg") if rd.get("axis_deg") is not None else 0.0))
    ea, ec = (math.sin(ab), -math.cos(ab)), (math.cos(ab), math.sin(ab))
    corners = [(x, y) for x in (-hw / 2, hw / 2) for y in (-hl / 2, hl / 2)]
    ha = max(abs(p[0] * ea[0] + p[1] * ea[1]) for p in corners)
    hx = max(abs(p[0] * ec[0] + p[1] * ec[1]) for p in corners)
    m_a, m_c = 6.0 + _roll(seed, "site_ma", 9), 6.0 + _roll(seed, "site_mc", 9)
    if kind in DROP_KINDS:      # long and thin along the crest
        m_a, m_c = (ha + m_a) * (0.6 + 0.1 * _roll(seed, "site_long", 7)) + m_a, 4.0 + _roll(seed, "site_mc", 5)
    lim = _extent_limit(plan, max(hw, hl)) or (EXTENT_CAP - 10.0)
    SC = SITE_CLEAR + grow      # (W4: grown where the drums would shut the keep's door in)
    A = max(ha + SC, min(ha + m_a, lim / 2.0 - a))
    B = max(hx + SC, min(hx + m_c, lim / 2.0 - a))
    clear = sbox(-hw / 2 - SC, -hl / 2 - SC, hw / 2 + SC, hl / 2 + SC)
    # (ditch fix R2-R1) an unwalled keep's would-be curtain keeps its door's stand clear: a porch or
    # forebuilding (massing, not rooms) carries the door past the rooms, and a curtain built later on
    # this line stood a drum in front of it (5df7d4cd). A box before the door reaches past its stand by
    # the wall's thickness and the outline is closed round it there (only there: the rest of the ring keeps
    # its place); the drums dodge it below. The house's door faces -y (keep_exterior_door).
    door = dclear = None
    if reserved:
        try:
            from db.castle_grounds import DOOR_STAND, keep_exterior_door
            ent = plan.get("entrance") or {}
            dp = keep_exterior_door((ent["x"], ent["y"]), plan.get("massing"))
        except (KeyError, TypeError, ImportError):
            dp = None
        if dp:
            door = (sx * (dp[0] - hc[0]), dp[1] - hc[1])          # from the house's centre, grounds frame
            keep_off = DOOR_STAND + WALL_T + DOOR_SLACK           # the line keeps this far off the door
            r_ = keep_off + WALL_T
            b0 = clear.bounds
            if door[1] - r_ < b0[1]:       # (the house's whole width: a face long enough for its drums)
                dclear = sbox(b0[0], door[1] - r_, b0[2], b0[1] + 1.0)
    rect = kind == "flat" and _chance(seed, "site_rect", SITE_RECT_P)
    if rect:
        ex = max(hw / 2 + max(m_c, SC), need / 2 + 1.0)
        ez = max(hl / 2 + max(m_a, SC), need / 2 + 1.0)
        shape0 = sbox(-ex, -ez if dclear is None else min(-ez, dclear.bounds[1]), ex, ez)
    else:
        nv = 5 + _roll(seed, "site_n", 4)
        rot = 2.0 * math.pi * _roll(seed, "site_rot", 360) / 360.0
        dg = min(A / max(1e-6, abs(g[0] * ea[0] + g[1] * ea[1])), B / max(1e-6, abs(g[0] * ec[0] + g[1] * ec[1])))
        dg = max(dg, (hw / 2 + SC) * abs(g[0]) + (hl / 2 + SC) * abs(g[1]) + 1.0)
        half = (need + 2.0) / 2.0
        span = math.atan2(half, dg) + 0.15
        pts = [(g[0] * dg - g[1] * s * half, g[1] * dg + g[0] * s * half) for s in (-1, 1)]
        for k in range(nv):
            th = rot + 2.0 * math.pi * (k + 0.6 * (_roll(seed, f"site_t{k}", 101) / 100.0 - 0.5)) / nv
            ca, sa = math.cos(th), math.sin(th)
            d = (ea[0] * ca + ec[0] * sa, ea[1] * ca + ec[1] * sa)
            if abs(math.atan2(d[0] * g[1] - d[1] * g[0], d[0] * g[0] + d[1] * g[1])) < span:
                continue                       # the gate front keeps its one straight run
            r = min(A / max(1e-6, abs(ca)), B / max(1e-6, abs(sa))) * (0.9 + 0.25 * _roll(seed, f"site_r{k}", 101) / 100.0)
            pts.append((d[0] * r, d[1] * r))
        # the joints are pushed out together until the ward holds the house (corners of the
        # house's own clearance would make short runs)
        for s in (1.0, 1.1, 1.2, 1.35, 1.5, 1.7):
            shape0 = MultiPoint([(x * s, z * s) for x, z in pts]).convex_hull
            if shape0.contains(clear):
                break
        else:
            shape0 = MultiPoint(pts + list(clear.exterior.coords)).convex_hull
        if dclear is not None:      # (drawn 2.5 m out: _tidy_ring lays its runs 2.5 m inside the outline)
            db_ = dclear.bounds
            shape0 = MultiPoint(list(shape0.exterior.coords) + [(db_[0], db_[1] - 2.5), (db_[2], db_[1] - 2.5)]).convex_hull
    if site.get("floor_rule"):
        # (CT-G) the outline pushed out until its court (inside its runs and walls, off the house) holds the template's
        # courtyard lots - while the grounds hold it: a plan wider than the grounds' share grows them, and the ground
        # is drawn per size (assemble.GROUNDS_FACTOR). The buildable ground still cuts it below (fit)
        from shapely import affinity
        from .assemble import GROUNDS_FACTOR
        cap, base = float(site["grounds_size"]) / GROUNDS_FACTOR - 2.0 * a, shape0
        hbox = sbox(-hw / 2 - 1.5, -hl / 2 - 1.5, hw / 2 + 1.5, hl / 2 + 1.5)
        for s_ in COURT_GROW:
            if shape0.buffer(-(2.5 + WALL_T + 1.5)).difference(hbox).area >= COURT_NEED_M2:
                break
            g_ = affinity.scale(base, s_, s_, origin=(0.0, 0.0))
            if max(g_.bounds[2] - g_.bounds[0], g_.bounds[3] - g_.bounds[1]) > cap:
                break
            shape0 = g_
    if dclear is not None:          # (the house's clearance, checked below, holds its door's stand too)
        clear = clear.union(dclear)
    jt = site.get("joint") or {}
    J = [tuple(map(float, q)) for q in (jt.get("junctions") or [])][:2]
    if jt.get("fit"):
        # (review B1) a fitted castle rebuilt from its first build's record (castle_fit.first_build: its crown, size and
        # site square) draws that ward again, and the town's junctions are that ward's own tower centres: as hard
        # vertices they only bent it (13fc1bd6's line moved 16.6 m, 5 more gates 3-14 m on the fit fixtures)
        J = []
    # (a pocket of wet or steep ground under 300 m2 inside the buildable ground is the bailey's:
    # the wall keeps off the larger ones)
    allowed = Polygon(rd["buildable"][0], [h for h in rd["buildable"][1:]
                                           if len(h) >= 3 and Polygon(h).area >= 300.0]).buffer(0)
    if jt.get("reserved") and len(jt["reserved"]) >= 3:
        res = Polygon(jt["reserved"]).buffer(0)
        hull = MultiPoint(list(res.exterior.coords) + J).convex_hull
        # (A9) the curtain may leave the buildable ground only to reach the junctions
        allowed = allowed.intersection(res).union(hull.difference(res)).buffer(0)

    def fit(H):
        sh = MultiPoint([(x + H[0], z + H[1]) for x, z in shape0.exterior.coords] + J).convex_hull
        got = sh.intersection(allowed)
        parts = [q for q in getattr(got, "geoms", [got]) if q.geom_type == "Polygon"]
        if not parts:
            return None
        return max(parts, key=lambda q: q.intersection(Point(H).buffer(1.0)).area * 1e6 + q.area)

    def hclear_at(H):
        if dclear is not None:
            from shapely import affinity
            return affinity.translate(clear, H[0], H[1])
        return sbox(*(v + H[k % 2] for k, v in enumerate(clear.bounds)))

    H, O = C, fit(C)
    if O is None:
        return _dbg("site ring: nothing of the outline on the buildable ground")
    # (P4c look fix L3) a lone walled castle on a scarp or ridge stands ON ITS BRINK: the house
    # walks toward the drop until its clearance (and a drum's room) meets the crest, so the
    # outline, cut by the buildable ground, runs along the crest with the drop at its back. The
    # scene's window follows the castle (plan["site"]["shift"], castle_site.scene_ground); the
    # house never turns (A6). A drop beyond half the grounds is not this castle's brink.
    brink = False
    # (FIT-1a, a crown_rule fort with no junctions) the keep takes the crown (castle_site's reading is read
    # from it), and a castle with a drop in reach - scarp, ridge, spur or a cliff coast, walled or an unwalled
    # keep's reserved line, lone or joined - reaches out to its brink: the ward is drawn on to each crest point
    # within its extent, so the buildable ground cuts it along the crest (the drop that side's defence)
    crown = bool((site.get("setting") or {}).get("crown_rule")) and not J     # (a fitted rebuild has none: above)
    if crown and rd.get("crown"):
        Hk = (float(rd["crown"][0]), float(rd["crown"][1]))
        Ok = fit(Hk)
        if Ok is not None:
            H, O, brink = Hk, Ok, True
        elif not reserved:
            # (review B2/B3) no ward on the crown's ground: no crown - assemble walls the castle again without it, rather
            # than at the centre on a reading taken from a crown it does not stand on. (The ward is not also made to hold
            # the house's clearance, as reach_out's is: on the fixtures that refused nearly every walled crown - the
            # crown's plateau is smaller than the keep's clearance by design, the edge benched - nor held to a non-fitted
            # joint's square: that refused 7 old-fixture crowns, and a world with crown_rule fits every seat town.)
            return _dbg("site ring: the crown's ground does not hold the house")
    cliff = kind == "coast" and (rd.get("coast") or {}).get("kind") == "cliff"
    if crown and (kind in DROP_KINDS or cliff):
        if cliff:
            cb = math.radians(float(rd["coast"]["side_deg"]))
            d0 = float(rd["coast"]["dist_m"])
            tips = [(C[0] + math.sin(cb) * d0, C[1] - math.cos(cb) * d0)]
        else:
            tips = [tuple(q) for q in rd.get("crest") or []]
        steep = [tuple(q) for q, b in zip(rd.get("crest") or [], rd.get("falls_deg") or [])
                 if b in (rd.get("steep_deg") or ())] or tips
        edge = allowed.boundary.difference(sbox(2.0, 2.0, S - 2.0, S - 2.0).exterior.buffer(1.5)).buffer(6.0)
        base = shape0

        def reach_out(Hn):
            # the ward drawn on 6 m past each crest point within its extent: the buildable ground makes the cut
            nonlocal shape0
            ext = [(q[0] - Hn[0] + (q[0] - Hn[0]) / L * 6.0, q[1] - Hn[1] + (q[1] - Hn[1]) / L * 6.0)
                   for q in tips for L in [math.hypot(q[0] - Hn[0], q[1] - Hn[1])] if 1.0 < L <= lim / 2.0 - a]
            shape0 = MultiPoint(list(base.exterior.coords) + ext).convex_hull if ext else base
            On = fit(Hn)
            if On is None or not On.buffer(0.5).contains(hclear_at(Hn)):
                return None
            return On.exterior.intersection(edge).length, shape0, Hn, On

        best = reach_out(H)
        # (CT-1b, PLAN_CT S5) crown_rule >= 2: the house stands at the scorer's seat, which weighed these brinks against
        # the crowns and the centre already - it never walks (`crown` above is true for rule 1 and 2 alike)
        scored = int((site.get("setting") or {}).get("crown_rule") or 0) >= 2
        if not brink and not reserved and not jt.get("fit") and not scored:      # (PLAN_FIT D3: a fitted castle's house never walks)
            # (no crown taken: the ground is level in reach) a walled house walks out to its brink, as L3 below:
            # toward the scarp's fall or a cliff's crest, as far as its clearance keeps on the ground - the walk
            # whose ward runs longest along the crest (an unwalled keep stands where its scene puts it)
            room = allowed.buffer(-3.0)
            ways = [math.atan2(q[0] - C[0], -(q[1] - C[1])) for q in steep]
            if kind == "scarp" and rd.get("fall_deg") is not None:
                ways.insert(0, math.radians(float(rd["fall_deg"])))
            for fb in ways:
                u, t_best = (math.sin(fb), -math.cos(fb)), 0
                for t in range(2, int(S / 2.0), 2):
                    if not room.contains(hclear_at((C[0] + u[0] * t, C[1] + u[1] * t))):
                        break
                    t_best = t
                got = reach_out((C[0] + u[0] * t_best, C[1] + u[1] * t_best)) if t_best >= 4 else None
                if got is not None and (best is None or got[0] > best[0] + 1.0):
                    best = got
        if best is not None and best[0] > 0.0:
            _, shape0, H, O = best
            brink = True
        else:
            shape0 = base
    elif kind in ("scarp", "ridge") and not reserved and not J and not jt.get("fit"):     # (PLAN_FIT D3)
        if kind == "scarp" and rd.get("fall_deg") is not None:
            fb = math.radians(float(rd["fall_deg"]))
        else:
            cr = min(rd.get("crest") or [C], key=lambda q: math.hypot(q[0] - C[0], q[1] - C[1]))
            fb = math.atan2(cr[0] - C[0], -(cr[1] - C[1]))
        u = (math.sin(fb), -math.cos(fb))
        room = allowed.buffer(-3.0)
        t_best = 0
        for t in range(2, int(S / 2.0), 2):
            if not room.contains(hclear_at((C[0] + u[0] * t, C[1] + u[1] * t))):
                break
            t_best = t
        if t_best >= 4:
            # the ward reaches on past the house toward the drop: the buildable ground cuts it at the crest
            keep0, ext = shape0, [(x + u[0] * 20.0, z + u[1] * 20.0) for x, z in shape0.exterior.coords]
            shape0 = MultiPoint(list(shape0.exterior.coords) + ext).convex_hull
            On = fit((C[0] + u[0] * t_best, C[1] + u[1] * t_best))
            if On is not None:
                H, O, brink = (C[0] + u[0] * t_best, C[1] + u[1] * t_best), On, True
            else:
                shape0 = keep0
    # a walled plan is centred on its whole bbox (finish): the house goes where that puts it.
    # Not for a joined castle (its junctions fix the outline: the scene's window onto the town
    # moves instead, plan["site"]["shift"]) nor for an unwalled keep's reserved line.
    for _ in range(0 if (reserved or J or brink or jt.get("fit")) else 6):
        bx = O.buffer(a).bounds
        d = (C[0] - (bx[0] + bx[2]) / 2.0, C[1] - (bx[1] + bx[3]) / 2.0)
        if math.hypot(*d) < 0.3:
            break
        for f in (1.0, 0.5, 0.25):          # a step that keeps the house on its ground
            Hn = (H[0] + f * d[0], H[1] + f * d[1])
            On = fit(Hn)
            if On is not None and On.buffer(0.5).contains(hclear_at(Hn)):
                H, O = Hn, On
                break
        else:
            break
    hclear = hclear_at(H)
    off = not O.buffer(0.5).contains(hclear)
    if off:
        # the fort stands on the brink (or its reservation is tight): the ward holds the house
        # and the terrace levels what it must; the ring leaves the buildable ground only there
        O = MultiPoint(list(O.exterior.coords) + list(hclear.exterior.coords)).convex_hull
        allowed = allowed.union(O)
    ring = _tidy_ring(O, J, hclear, allowed, a)
    if ring is None:
        return _dbg("site ring: no tidy ring")
    # (fix round (c): the commonest fallback was "the curtain would stand N m off its ground")
    # tidying can move the ward's bbox off the centre the house was placed for: the house is
    # placed again for the tidied ring, while the house keeps its ground
    for _ in range(0 if (reserved or J or off or brink or jt.get("fit")) else 4):
        bx = Polygon(ring).buffer(a).bounds
        d = (C[0] - (bx[0] + bx[2]) / 2.0, C[1] - (bx[1] + bx[3]) / 2.0)
        if math.hypot(*d) < 1.0:
            break
        Hn = (H[0] + d[0], H[1] + d[1])
        On = fit(Hn)
        if On is None or not On.buffer(0.5).contains(hclear_at(Hn)):
            break
        rn = _tidy_ring(On, J, hclear_at(Hn), allowed, a)
        if rn is None:
            break
        H, O, ring, hclear = Hn, On, rn, hclear_at(Hn)
    if r2:
        ring = _space_ring(ring, J, hclear, allowed, a)
    # the gate run: the one facing the gate's way, long enough for the gatehouse
    # (fix round (c)) a small ward whose gate-facing run cannot seat the gatehouse between drums
    # of the rolled size takes slimmer drums (a smaller apothem) before it gives up its ground
    best = None
    for a2 in [a] + sorted((x for x in APOTHEMS if x < a), reverse=True):
        need = GATE_W + 6.5 * a2 + 6.0
        for i in range(len(ring)):
            p, q = ring[i], ring[(i + 1) % len(ring)]
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            out = ((q[1] - p[1]) / L, -(q[0] - p[0]) / L)        # CCW: the right normal is outward
            f = out[0] * g[0] + out[1] * g[1]
            # (KR K1, 11-16) a lone unwalled keep's reserved gate faces the way its road comes in (rd gate_deg: the county
            # road's bearing, turned off a drop): the run the gate's ray from the house crosses, else the
            # run facing it best; a walled castle's (its gate's place as before) and a joined one's keep the best-facing run's middle
            cr = 0.0
            if reserved and not J:
                den = g[0] * (q[1] - p[1]) - g[1] * (q[0] - p[0])
                if abs(den) > 1e-9:
                    s_ = ((p[0] - H[0]) * (q[1] - p[1]) - (p[1] - H[1]) * (q[0] - p[0])) / den
                    t_ = ((p[0] - H[0]) * g[1] - (p[1] - H[1]) * g[0]) / den
                    cr = 1.0 if (s_ > 0.0 and -1e-6 <= t_ <= 1.0 + 1e-6) else 0.0
            f_ = f
            if jt.get("fit") and (jt.get("gate_mouth") or jt.get("gate")):
                # (FIT-2b, a fitted plan re-solved) the qualifying run nearest the town's gate point, so the street still meets it
                # (review B5: its gate mouth when the joint has one - the gate point is the street's end, 20+ m out)
                gx, gz = (float(v) for v in (jt.get("gate_mouth") or jt["gate"]))
                tt = min(1.0, max(0.0, ((gx - p[0]) * (q[0] - p[0]) + (gz - p[1]) * (q[1] - p[1])) / (L * L)))
                f_ = -math.hypot(gx - (p[0] + tt * (q[0] - p[0])), gz - (p[1] + tt * (q[1] - p[1])))
            # (C2) a rule-2 gate prefers a run facing its way (within 60 deg) long enough to keep its drums TOWER_GAP off
            # the corner drums - not a fitted one's, whose run is the one nearest the town's gate
            roomy = (r2 and f >= 0.5 and L >= 2.0 * (TOWER_GAP + GATE_W / 2 + a2 + 0.15)
                     and not (jt.get("fit") and (jt.get("gate_mouth") or jt.get("gate"))))
            key = (cr, roomy, f_) if r2 else (cr, f_)
            if L >= need and f >= 0.26 and (best is None or key > best[0]):
                best = (key, i)
        if best is not None:
            a = a2
            break
    if best is None:
        return _dbg(f"site ring: no run faces the gate (need {need:.1f}; runs "
                    f"{[(round(math.hypot(ring[(i + 1) % len(ring)][0] - ring[i][0], ring[(i + 1) % len(ring)][1] - ring[i][1]), 1)) for i in range(len(ring))]})")
    i = best[1]
    p, q = ring[i], ring[(i + 1) % len(ring)]
    gp = ((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0)
    if reserved and not J:       # (K1: the gate aimed where the ray meets the run's line; _build_outline keeps it between its drums)
        den = g[0] * (q[1] - p[1]) - g[1] * (q[0] - p[0])
        if abs(den) > 1e-9:
            t_ = min(0.85, max(0.15, ((p[0] - H[0]) * g[1] - (p[1] - H[1]) * g[0]) / den))
            gp =(p[0] + (q[0] - p[0]) * t_, p[1] + (q[1] - p[1]) * t_)
    # a long run takes a mural drum at its middle (the gate run keeps its gatehouse instead)
    # (R2-R1) a mural drum never stands before the keep's door: it slides along its run, or is left out
    dw = (H[0] + door[0], H[1] + door[1]) if door else None
    r_t = (keep_off + 1.1 * a + WALL_T) if door else 0.0     # (a drum stands up to a wall's depth in off its joint)
    out = []
    for k in range(len(ring)):
        p, q = ring[k], ring[(k + 1) % len(ring)]
        out.append(p)
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        m = int(L // SITE_RUN_SPLIT) + 1 if (L > SITE_RUN_SPLIT and k != i) else 1
        if r2:      # (C2) bays of about TOWER_BAY: a 51 m run takes one mural drum, a 50 m run none
            m = max(1, int(L / TOWER_BAY + 0.5)) if k != i else 1
        ts = [s / m for s in range(1, m)]
        if dw is not None and ts:
            got, prev, short = [], 0.0, max(2.0 * a + MIN_WALK + 1.5, TOWER_GAP if r2 else 0.0) / L
            for t0 in ts:
                for dt in [0.0] + [sg * j * 1.0 / L for j in range(1, int(L / 2)) for sg in (1, -1)]:
                    t = t0 + dt
                    if (t - prev >= short and 1.0 - t >= short and
                            math.hypot(p[0] + (q[0] - p[0]) * t - dw[0], p[1] + (q[1] - p[1]) * t - dw[1]) >= r_t):
                        got.append(t)
                        prev = t
                        break
            if got != ts:
                out += [(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t) for t in got]
                continue
        out += [(p[0] + (q[0] - p[0]) * s / m, p[1] + (q[1] - p[1]) * s / m) for s in range(1, m)]
    ring = out
    if dw is not None:
        # (a joint all but in line with its neighbours, before the door, is no corner: its drum goes)
        for k in reversed(range(len(ring))):
            p, v, q = ring[k - 1], ring[k], ring[(k + 1) % len(ring)]
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            if (len(ring) > 3 and L > 1e-6 and math.hypot(v[0] - dw[0], v[1] - dw[1]) < r_t
                    and abs((q[0] - p[0]) * (v[1] - p[1]) - (q[1] - p[1]) * (v[0] - p[0])) / L < 1.5):
                del ring[k]

    def to_plan(pt):
        return (hc[0] + sx * (pt[0] - H[0]), hc[1] + (pt[1] - H[1]))
    pring = [to_plan(pt) for pt in ring]
    pring = [list(c) for c in orient(Polygon(pring), 1.0).exterior.coords[:-1]]
    so = {"ring": pring, "gate": list(to_plan(gp)), "aim": reserved and not J, "shape": "rect" if rect else "polygon",
          "house": [round(H[0] - C[0], 2), round(H[1] - C[1], 2)], "a": a, "kind": kind, "off_ground": off,
          "brink": brink, "outline": [[round(x - C[0], 2), round(z - C[1], 2)] for x, z in ring]}
    if r2:
        so["r2"] = True     # (_gate_t: the gatehouse's drums kept off the corner drums)
    return so


def _tidy_ring(O, J, hclear, allowed, a) -> list | None:
    """O's exterior (CCW, grounds frame) with every run long enough for a walk between two
    drums and every joint at an angle a drum can stand at; long runs split for a mural drum.
    The junctions J are hard vertices; a dropped vertex must keep the house clear and the
    ring on the allowed ground."""
    from shapely.geometry import Point, Polygon
    from shapely.geometry.polygon import orient

    emin = 2.0 * a + MIN_WALK + 1.6
    # the buildable edge is a smooth curve: walls are straight runs a little inside it
    g = O.buffer(-2.5, join_style=2).simplify(2.5, preserve_topology=True)
    g = max(getattr(g, "geoms", [g]), key=lambda q: q.area) if not g.is_empty else g
    if g.is_empty or g.geom_type != "Polygon" or not g.buffer(0.5).contains(hclear):
        g = O.simplify(2.0, preserve_topology=True)
    V = [tuple(c) for c in orient(Polygon(g.exterior), 1.0).exterior.coords[:-1]]
    for j in J:
        if not any(math.hypot(v[0] - j[0], v[1] - j[1]) < 0.2 for v in V):
            k = min(range(len(V)), key=lambda i: math.hypot(V[i][0] - j[0], V[i][1] - j[1]))
            V[k] = j
    hard = lambda v: any(math.hypot(v[0] - j[0], v[1] - j[1]) < 0.2 for j in J)
    okay = allowed.buffer(2.5)

    def angle(i):
        p, v, q = V[i - 1], V[i], V[(i + 1) % len(V)]
        a1 = math.atan2(p[1] - v[1], p[0] - v[0])
        a2 = math.atan2(q[1] - v[1], q[0] - v[0])
        return math.degrees((a1 - a2) % (2.0 * math.pi))      # interior angle, CCW ring

    hulled = False
    for _ in range(60):
        n = len(V)
        if n < 3:
            return None
        bad = []
        for i in range(n):
            L = math.hypot(V[(i + 1) % n][0] - V[i][0], V[(i + 1) % n][1] - V[i][1])
            if L < emin:
                bad += [(L, i), (L, (i + 1) % n)]
            ang = angle(i)
            lo_a, hi_a = (40.0, 300.0) if hard(V[i]) else SITE_ANGLES
            if not lo_a <= ang <= hi_a or (172.0 <= ang <= 188.0 and not hard(V[i])):
                bad.append((0.0, i))
        if not bad:
            break
        done = False
        for _L, i in sorted(bad):
            # a junction never moves: its neighbours give way instead
            for k in ([i] if not hard(V[i]) else [(i - 1) % n, (i + 1) % n]):
                W = V[:k] + V[k + 1:]
                if hard(V[k]) or len(W) < 3:
                    continue
                Pg = Polygon(W)
                if Pg.is_valid and Pg.buffer(0.5).contains(hclear) and okay.contains(Pg):
                    V, done = W, True
                    break
            if done:
                break
        for L, i in ([] if done else sorted(b for b in bad if b[0] > 0.0)):
            # a short run's two joints merged where the runs either side of it meet
            j = (i + 1) % n
            if hard(V[i]) or hard(V[j]):
                continue
            p0, p1, q0, q1 = V[i - 1], V[i], V[j], V[(j + 1) % n]
            d1, d2 = (p1[0] - p0[0], p1[1] - p0[1]), (q1[0] - q0[0], q1[1] - q0[1])
            den = d1[0] * d2[1] - d1[1] * d2[0]
            if abs(den) < 1e-6:
                continue
            t = ((q0[0] - p0[0]) * d2[1] - (q0[1] - p0[1]) * d2[0]) / den
            x = (p0[0] + d1[0] * t, p0[1] + d1[1] * t)
            if t < 1.0 or math.hypot(x[0] - p1[0], x[1] - p1[1]) > 2.0 * emin:
                continue
            W = [x if k == i else V[k] for k in range(n) if k != j]
            Pg = Polygon(W)
            if Pg.is_valid and Pg.buffer(0.5).contains(hclear) and okay.contains(Pg):
                V, done = W, True
                break
        # (fix round (c): half the castles that fell back to the legacy ring stuck here) a
        # sharp or deep joint that can be neither dropped nor merged is cut across instead -
        # two joints at (180 + angle) / 2, a run of emin between them - and, failing that, a
        # lone castle's ring is taken convex where that keeps it on its ground
        for L, i in ([] if done else sorted(b for b in bad if b[0] == 0.0)):
            th = angle(i)
            if hard(V[i]) or 172.0 <= th <= 188.0:
                continue
            p, v, q = V[i - 1], V[i], V[(i + 1) % n]
            lp, lq = math.hypot(p[0] - v[0], p[1] - v[1]), math.hypot(q[0] - v[0], q[1] - v[1])
            d = emin / max(0.2, 2.0 * math.sin(math.radians(th) / 2.0))
            if d > min(lp, lq) - 1.0:
                continue
            W = V[:i] + [(v[0] + (p[0] - v[0]) * d / lp, v[1] + (p[1] - v[1]) * d / lp),
                         (v[0] + (q[0] - v[0]) * d / lq, v[1] + (q[1] - v[1]) * d / lq)] + V[i + 1:]
            Pg = Polygon(W)
            if Pg.is_valid and Pg.buffer(0.5).contains(hclear) and okay.contains(Pg):
                V, done = W, True
                break
        if not done and not J and not hulled:
            hulled = True
            Pg = orient(Polygon(V).convex_hull, 1.0)
            if okay.contains(Pg) and len(Pg.exterior.coords) > 3:
                V, done = [tuple(c) for c in Pg.exterior.coords[:-1]], True
        if not done:
            if all(L > 0.0 or 172.0 <= angle(i) <= 188.0 for L, i in bad if L == 0.0) \
                    and not any(L > 0.0 for L, _i in bad):
                break           # only near-straight joints left: a drum on a straight run
            return _dbg(f"site ring: tidy stuck at {len(V)} joints, {sorted(bad)[:3]}")
    return V


def _space_ring(V, J, hclear, allowed, a) -> list:
    """(C2, rule 2) The tidied ring ``V`` with no run shorter than TOWER_GAP where that can be had: of a short run's two
    joints the nearer-straight one goes when it is no corner (interior angle within CORNER_DEG..360-CORNER_DEG), else
    the two corners merge where the runs either side meet, else one goes; each change keeps the house clear, the ring
    on its ground, its runs and angles buildable (as _tidy_ring) and at least 92% of the ward. Junctions never move."""
    from shapely.geometry import Polygon

    okay, emin = allowed.buffer(2.5), 2.0 * a + MIN_WALK + 1.6
    # (the court - inside the walls, off the house's clearance - is what the outbuildings stand in: f8b645df's crown was
    # given up by castle_plan._crown_keeps_lots when its drops cost the court an outbuilding)
    court = lambda Pg: Pg.buffer(-WALL_T, join_style=2).difference(hclear).area
    area0, court0 = Polygon(V).area, court(Polygon(V))
    hard = lambda v: any(math.hypot(v[0] - j[0], v[1] - j[1]) < 0.2 for j in J)
    run = lambda W, i: math.hypot(W[(i + 1) % len(W)][0] - W[i][0], W[(i + 1) % len(W)][1] - W[i][1])

    def angle(W, i):
        p, v, q = W[i - 1], W[i], W[(i + 1) % len(W)]
        return math.degrees((math.atan2(p[1] - v[1], p[0] - v[0]) - math.atan2(q[1] - v[1], q[0] - v[0])) % (2.0 * math.pi))

    def ok(W, lo):
        if len(W) < 3:
            return False
        Pg = Polygon(W)
        if not (Pg.is_valid and Pg.area >= 0.92 * area0 and Pg.buffer(0.5).contains(hclear) and okay.contains(Pg)
                and court(Pg) >= COURT_KEEP * court0):
            return False
        # (only the joints the change moved are judged: a merged corner already stands below SITE_ANGLES)
        was = {(V[i - 1], V[i], V[(i + 1) % len(V)]) for i in range(len(V))}
        return all(run(W, i) >= emin and ((W[i - 1], W[i], W[(i + 1) % len(W)]) in was or (
            (40.0 <= angle(W, i) <= 300.0) if hard(W[i]) else (lo <= angle(W, i) <= SITE_ANGLES[1])))
            for i in range(len(W)))

    is_soft = lambda k: CORNER_DEG <= angle(V, k) <= 360.0 - CORNER_DEG
    # (then a run under TOWER_TYP loses a joint that is no corner: bays of 28-40 m, the corners kept)
    stuck = -1
    for _ in [0] * 40 + [1] * 40:
        if _ == stuck:
            continue
        n, done, gap = len(V), False, (TOWER_GAP, TOWER_TYP)[_]
        for _L, i in sorted((run(V, i), i) for i in range(n) if run(V, i) < gap):
            j = (i + 1) % n
            ks = [k for k in sorted((i, j), key=lambda k: abs(180.0 - angle(V, k))) if not hard(V[k]) and (not _ or is_soft(k))]
            drops = [V[:k] + V[k + 1:] for k in ks]
            soft = bool(drops) and is_soft(ks[0])
            merged = []
            p0, p1, q0, q1 = V[i - 1], V[i], V[j], V[(j + 1) % n]
            d1, d2 = (p1[0] - p0[0], p1[1] - p0[1]), (q1[0] - q0[0], q1[1] - q0[1])
            den = d1[0] * d2[1] - d1[1] * d2[0]
            if not _ and not hard(p1) and not hard(q0) and abs(den) > 1e-6:
                t = ((q0[0] - p0[0]) * d2[1] - (q0[1] - p0[1]) * d2[0]) / den
                if t >= 1.0:
                    x = (p0[0] + d1[0] * t, p0[1] + d1[1] * t)
                    merged = [[x if k == i else V[k] for k in range(n) if k != j]]
            # (two corners merged make one sharper corner: a drum stands on it down to MERGE_DEG, as a junction's does)
            for W in (drops[:1] + merged + drops[1:]) if soft else (merged + drops):
                if ok(W, MERGE_DEG if merged and W is merged[0] else SITE_ANGLES[0]):
                    V, done = W, True
                    break
            if done:
                break
        if not done:
            stuck = _
    return V


DOOR_WAY = 1.2     # (W4) half the way a keep's door keeps to its gate past the drums (a 2.2 m path, a margin)


def _gate_t(so: dict, seed, lo: float, hi: float, t_of) -> float:
    """Where along its run the gatehouse stands: a lone castle's (so["aim"], KR K1) where the gate's ray
    meets the run, kept between its drums; else the run's free middle, slid by a roll. (C2) A rule-2 ring's gate keeps
    its drums TOWER_GAP off the run's corner drums where the run is long enough, else stands at its middle."""
    if so.get("r2"):
        mid, extra = (lo + hi) / 2.0, TOWER_GAP + GATE_W / 2 + float(so["a"]) + 0.15 - (3.2 * float(so["a"]) + 1.2 + GATE_W / 2)
        lo, hi = min(mid, lo + max(0.0, extra)), max(mid, hi - max(0.0, extra))
    if so.get("aim"):
        return min(max(lo, hi), max(lo, t_of(so["gate"])))
    return (lo + hi) / 2.0 + ((_roll(seed, "site_gdx", 9) - 4) / 4.0) * max(0.0, min(hi - lo, 8.0)) / 2.0


def _door_way(plan: dict, seed, so: dict) -> bool:
    """(W4) Does a path DOOR_WAY * 2 wide run inside ``so``'s ring from the keep door's stand to the
    gate, past the house (its served facade) and the drums _build_outline would stand (octagons of
    apothem a), as the ground's paths walk it once the curtain is built? True when there is no door
    to judge."""
    from shapely.geometry import Point, Polygon, box as sbox
    from shapely.ops import unary_union

    try:
        from db.castle_grounds import DOOR_STAND, keep_exterior_door
        ent = plan.get("entrance") or {}
        dp = keep_exterior_door((ent["x"], ent["y"]), plan.get("massing"))
    except (KeyError, TypeError, ImportError):
        dp = None
    verts = [tuple(p) for p in so["ring"]]
    n, a = len(verts), float(so["a"])
    if not dp or n < 3:
        return True
    eu, en = [], []
    for i in range(n):
        p, q = verts[i], verts[(i + 1) % n]
        L = math.hypot(q[0] - p[0], q[1] - p[1]) or 1.0
        eu.append(((q[0] - p[0]) / L, (q[1] - p[1]) / L))
        en.append((-eu[-1][1], eu[-1][0]))
    ctr = []
    for i in range(n):
        na, nb = en[i - 1], en[i]
        dot = max(-0.89, na[0] * nb[0] + na[1] * nb[1])
        ctr.append((verts[i][0] + WALL_T / 2 * (na[0] + nb[0]) / (1.0 + dot), verts[i][1] + WALL_T / 2 * (na[1] + nb[1]) / (1.0 + dot)))
    gi = min(range(n), key=lambda i: _wall_band(verts[i], eu[i], en[i], 0.0, math.hypot(
        verts[(i + 1) % n][0] - verts[i][0], verts[(i + 1) % n][1] - verts[i][1])).distance(Point(so["gate"])))
    u, nv, base = eu[gi], en[gi], verts[gi]
    t_of = lambda pt: (pt[0] - base[0]) * u[0] + (pt[1] - base[1]) * u[1]
    gap = 3.2 * a + 1.2 + GATE_W / 2
    lo, hi = t_of(ctr[gi]) + gap, t_of(ctr[(gi + 1) % n]) - gap
    gt = _gate_t(so, seed, lo, hi, t_of)
    gc = (base[0] + u[0] * gt, base[1] + u[1] * gt)
    drums = ctr + [(gc[0] + u[0] * sg * (GATE_W / 2 + a + 0.15) + nv[0] * WALL_T / 2,
                    gc[1] + u[1] * sg * (GATE_W / 2 + a + 0.15) + nv[1] * WALL_T / 2) for sg in (-1, 1)]
    house = unary_union([G.shape_of(r) for r in plan["rooms"] if int(r["z"]) >= 0] +
                        [sbox(float(m["x1"]), float(m["y1"]), float(m["x2"]), float(m["y2"]))
                         for m in plan.get("massing") or () if m.get("kind") != "gate" and "x1" in m]).buffer(DOOR_SLACK)
    stone = unary_union([house] + [Point(x, z).buffer(1.04 * a, quad_segs=2) for x, z in drums])
    way = Polygon(verts).buffer(-WALL_T, join_style=2, mitre_limit=8.0).difference(stone).buffer(-DOOR_WAY)
    stand = Point(dp[0], dp[1] - DOOR_STAND)
    gin = Point(gc[0] + nv[0] * (WALL_T / 2 + a + DOOR_WAY + 0.4), gc[1] + nv[1] * (WALL_T / 2 + a + DOOR_WAY + 0.4))
    return any(g.distance(stand) <= DOOR_WAY and g.distance(gin) <= 0.5 for g in getattr(way, "geoms", [way]))


def _build_outline(plan: dict, seed, so: dict) -> bool:
    """The curtain on its ground: walls along ``so["ring"]``, a drum on every joint, the
    gatehouse (twin drums, a yawed passage) on the run through ``so["gate"]``, wall walks
    cut against the drums, the yards inside - the attached ward's parts on a closed ring, and
    the same audit before anything is committed."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union

    rooms = plan["rooms"]
    have = {r["key"] for r in rooms}
    by_key = {r["key"]: r for r in rooms}
    old_shapes = {r["key"]: G.shape_of(r) for r in rooms}
    z0 = [r for r in rooms if int(r["z"]) == 0]
    if not z0:
        return False
    house = unary_union([old_shapes[r["key"]] for r in rooms if int(r["z"]) >= 0]).buffer(0)
    house0 = unary_union([old_shapes[r["key"]] for r in z0]).buffer(0)
    verts = [tuple(p) for p in so["ring"]]
    n, a = len(verts), float(so["a"])
    wall_h = BASE_H + STOREY_H
    eu, en, elen = [], [], []
    for i in range(n):
        p, q = verts[i], verts[(i + 1) % n]
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        if L < 2.0 * a + MIN_WALK + 1.0:
            return False
        eu.append(((q[0] - p[0]) / L, (q[1] - p[1]) / L))
        en.append((-eu[-1][1], eu[-1][0]))
        elen.append(L)
    ring_poly = Polygon(verts)
    wx, wy = ring_poly.centroid.x, ring_poly.centroid.y
    new = _New()
    kept, cnt = [], {"t": 0, "w": 0}

    def tower(stem, shp, gate_tower=False):
        if (shp.intersection(house).area > 0.05 or any(shp.intersects(s) for _s, s in kept)
                or any(f"{stem}_{z}" in have or f"{stem}_room_{z}" in have for z in (0, 1))):
            return False
        cnt["t"] += 1
        ordw = ORDINALS[(cnt["t"] - 1) % len(ORDINALS)]
        letter = _outer_letter(shp.centroid.x, shp.centroid.y, wx, wy)
        split = P.split_tower(shp, cell=STAIR_CELL, prefer=(wx, wy))
        if split is None or not _valid_ring(split["chamber_poly"]):
            rect, ring = P.inscribed_box(shp), _room_ring(shp)
            if rect is None or ring is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
                return False
            for z in (0, 1):
                new.room(f"{stem}_{z}", f"{ordw} {'Gate' if gate_tower else 'Stair'} Turret", z, rect,
                         "stairs", windows="outer", outer=letter, poly=ring)
        else:
            for z in (0, 1):
                new.room(f"{stem}_{z}", f"{ordw} {'Gate' if gate_tower else 'Tower'} Stair", z,
                         split["stair_rect"], "stairs", windows="outer", outer=letter)
                nm = (("Guard Chamber" if z == 0 else "Upper Guard Chamber") if gate_tower
                      else ("Tower Lodging" if z == 0 else "Upper Tower Room"))
                new.room(f"{stem}_room_{z}", f"{ordw} {nm}", z, split["chamber_rect"],
                         "guard_room" if gate_tower else "lodging", windows="outer", outer=letter,
                         poly=split["chamber_poly"], reserved=not gate_tower, privacy=0 if gate_tower else 3)
                if not new.door(f"{stem}_{z}", f"{stem}_room_{z}"):
                    return False
        new.stairs.append([f"{stem}_0", f"{stem}_1"])
        new.box("tower", shp.bounds, BASE_H + STOREY_H + 2.5, "merlons", "cyl")
        kept.append((stem, shp))
        return True

    def drum(c, along):
        # an octagon turned square to its run, so the walk and the gate passage meet a face
        ca, sa = along
        return Polygon([(c[0] + (x - c[0]) * ca - (y - c[1]) * sa, c[1] + (x - c[0]) * sa + (y - c[1]) * ca)
                        for x, y in G.round_tower(c[0], c[1], a, sides=8)[0]])

    ctr = []
    for i in range(n):
        na, nb = en[i - 1], en[i]
        dot = na[0] * nb[0] + na[1] * nb[1]
        if dot <= -0.9:
            return False
        ctr.append((verts[i][0] + WALL_T / 2 * (na[0] + nb[0]) / (1.0 + dot),
                    verts[i][1] + WALL_T / 2 * (na[1] + nb[1]) / (1.0 + dot)))
        if not tower(f"cwas_t{i}", drum(ctr[i], eu[i])):
            return False
    # the gatehouse, on the run through so["gate"], slid by a roll along its free length
    gi = min(range(n), key=lambda i: _wall_band(verts[i], eu[i], en[i], 0.0, elen[i]).distance(Point(so["gate"])))
    u, nv, base = eu[gi], en[gi], verts[gi]
    t_of = lambda pt: (pt[0] - base[0]) * u[0] + (pt[1] - base[1]) * u[1]
    gap = 3.2 * a + 1.2 + GATE_W / 2          # drum centre -> gate centre, the drums an octagon apart
    lo, hi = t_of(ctr[gi]) + gap, t_of(ctr[(gi + 1) % n]) - gap
    if lo > hi:
        return False
    gt = _gate_t(so, seed, lo, hi, t_of)
    gate_key, gate_kind, gate_name = _gate_names(have, [])
    gcx, gcy = base[0] + u[0] * gt, base[1] + u[1] * gt
    org = (gcx - u[0] * GATE_W / 2 - nv[0] * GATE_PORCH, gcy - u[1] * GATE_W / 2 - nv[1] * GATE_PORCH)
    f = Strip(key=gate_key, origin=org, axis=u, depth=GATE_PORCH + WALL_T,
              run=(0.0, GATE_W)).room_fields(0.0, 0.0, GATE_W, GATE_PORCH + WALL_T)
    new.room(gate_key, gate_name, 0, f["rect"], gate_kind, windows="none",
             outer=_outer_letter(gcx - nv[0], gcy - nv[1], wx, wy), yaw=f.get("yaw"),
             pivot=f.get("pivot"), role="outer_gate" if gate_key == "outer_gate" else None)
    _chain_boxes(new, "gate", base, u, nv, gt - GATE_W / 2 - 0.2, gt + GATE_W / 2 + 0.2,
                 -GATE_PORCH - 0.2, WALL_T + 0.2, wall_h + 1.8, "merlons")
    for q, sgn in enumerate((-1, 1)):
        o = sgn * (GATE_W / 2 + a + 0.15)
        dc = (gcx + u[0] * o + nv[0] * WALL_T / 2, gcy + u[1] * o + nv[1] * WALL_T / 2)
        if not tower(f"cwas_g{q}", drum(dc, u), True):
            return False
        new.door(f"cwas_g{q}_0", gate_key) or new.door(f"cwas_g{q}_room_0", gate_key)
    gate_block = (gt - GATE_W / 2 - 2 * a - 0.3, gt + GATE_W / 2 + 2 * a + 0.3)
    # the wall: masonry the whole ring but the gate; a walk on every free stretch of it
    if any(_wall_band(verts[i], eu[i], en[i], 0.0, elen[i]).intersection(house.buffer(-0.25)).area > 0.5
           for i in range(n)):
        return False
    walled = unary_union([s for _s, s in kept] + [new.shapes[gate_key]])
    walks = []
    for i in range(n):
        for gpoly in _free_bands(verts[i], eu[i], en[i], elen[i], walled, MIN_WALK):
            ring, rect = _room_ring(gpoly), P.inscribed_box(gpoly, clear=0.02)
            if ring is None or rect is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.25:
                continue
            cnt["w"] += 1
            key = f"cwas_walk{cnt['w']}"
            if key in have:
                return False
            c = gpoly.centroid
            new.room(key, f"{ORDINALS[(cnt['w'] - 1) % len(ORDINALS)]} Wall Walk", 1, rect, "battlements",
                     windows="none", outer=_outer_letter(c.x, c.y, wx, wy), poly=ring)
            walks.append(key)
            walled = unary_union([walled, new.shapes[key]])
        mass = [(0.0, gate_block[0]), (gate_block[1], elen[i])] if i == gi else [(0.0, elen[i])]
        for s0, s1 in mass:
            _chain_boxes(new, "wall", verts[i], eu[i], en[i], s0, s1, 0.0, WALL_T, wall_h, "merlons")
    # the yards: the ring's inside less the house, the drums and the gate, cut straight
    inner = ring_poly.buffer(-WALL_T, join_style=2, mitre_limit=8.0)
    region = inner.difference(unary_union([house0] + [s for _s, s in kept] + [new.shapes[gate_key]]).buffer(0))
    pieces = []
    for g0 in [q for q in getattr(region, "geoms", [region]) if q.geom_type == "Polygon"]:
        for g1 in P.cap_pieces(g0, 0, cap=COURT_CAP):
            pieces.extend(P.cap_pieces(g1, 1, cap=COURT_CAP))
    yards = []
    for gpoly in [q for q in pieces if not q.interiors and q.area >= YARD_MIN_AREA]:
        rect, ring = P.inscribed_box(gpoly, clear=0.05), _room_ring(gpoly)
        if rect is None or ring is None or min(rect[2] - rect[0], rect[3] - rect[1]) < 1.3:
            continue
        key = f"cwas_yard{len(yards) + 1}"
        if key in have:
            return False
        nm = "Bailey" if len(pieces) == 1 else f"{ORDINALS[len(yards) % len(ORDINALS)]} Bailey"
        new.room(key, nm, 0, rect, "inner_court", windows="none", outer="S", poly=_unambiguous(ring))
        yards.append(key)
    if not yards:
        return False
    for x in range(len(yards)):
        for y in yards[x + 1:]:
            new.door(yards[x], y)
    for y in yards:
        new.door(y, gate_key)
        for stem, _s in kept:
            new.door(y, f"{stem}_0")
            new.door(y, f"{stem}_room_0")
    for key in walks:
        for stem, _s in kept:
            new.door(key, f"{stem}_1")
            new.door(key, f"{stem}_room_1")
    # the house: its old front door and whatever opened onto a court now open onto the bailey
    court_keys = {r["key"] for r in rooms if r["kind"] in COURT_KINDS}
    outward = {plan["entrance"]["room"]} | {d["b"] for d in plan["doors"] if d["a"] in court_keys} \
        | {d["a"] for d in plan["doors"] if d["b"] in court_keys}
    joined = 0
    for k_ in sorted(outward):
        r = by_key.get(k_)
        for y in (yards if r is not None and int(r["z"]) == 0 else []):
            if P.straight_span(old_shapes[k_], new.shapes[y]) >= 0.9:
                new.doors.append((y, k_))
                joined += 1
    if not joined:
        best = max(((P.straight_span(old_shapes[r["key"]], new.shapes[y]), y, r["key"])
                    for r in z0 for y in yards), default=None)
        if best is None or best[0] < 0.9:
            return False
        new.doors.append((best[1], best[2]))
    if not _audit_and_commit(plan, new, old_shapes, gate_key):
        return False
    plan["entrance"] = {"room": gate_key, "x": round(gcx - nv[0] * GATE_PORCH, 3),
                        "y": round(gcy - nv[1] * GATE_PORCH, 3), "kind": "portal"}
    plan["storeys"] = max(int(plan.get("storeys") or 1), 2)
    plan.setdefault("style", {})["curtain"] = {
        "mode": "site", "attach_side": None, "sides": n, "shape": so["shape"], "towers": len(kept),
        "tower_shape": "octagon", "apothem": a, "thickness": WALL_T, "wall_h": wall_h,
        "yards": len(yards), "ground": so["kind"], "house": so["house"], "outline": so["outline"],
        "off_ground": so["off_ground"]}
    if so.get("brink"):
        plan["style"]["curtain"]["brink"] = True
    return True


# -----------------------------------------------------------------------------
# Pure curtain-outline & would-be-curtain helpers (Package P2, Step C)
# -----------------------------------------------------------------------------


CURTAIN_GATE_PASSAGE_ARCHES = frozenset({"tower", "hall_tower", "long_house"})


def is_curtain_room(room: dict, archetype: str | None = None) -> bool:
    """True when ``room`` was emitted by ``curtain.py`` rather than the house."""
    key = str(room.get("key") or "")
    if key in ("outer_gate", "barbican_gate"):
        return True
    if key == "gate_passage" and archetype in CURTAIN_GATE_PASSAGE_ARCHES:
        return True
    if key.startswith(("cw_", "cwa")):
        return True
    if key.startswith(("ct", "gt")) and len(key) >= 4 and key[2].isdigit():
        return True
    return False


def _canonical_ring(coords, dx: float, dy: float) -> list[list[float]]:
    pts_raw = list(coords)
    if len(pts_raw) >= 2 and pts_raw[0] == pts_raw[-1]:
        pts_raw = pts_raw[:-1]
    pts: list[list[float]] = []
    for x, y in pts_raw:
        pt = [round(float(x) - dx, 2), round(float(y) - dy, 2)]
        if not pts or pt != pts[-1]:
            pts.append(pt)
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 3:
        return pts
    start = min(range(len(pts)), key=lambda i: (pts[i][0], pts[i][1]))
    return pts[start:] + pts[:start]


def _shift_plan_coords(plan: dict, dx: float, dy: float) -> None:
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
        return

    def sh(rect):
        return [
            round(float(rect[0]) + dx, 3),
            round(float(rect[1]) + dy, 3),
            round(float(rect[2]) + dx, 3),
            round(float(rect[3]) + dy, 3),
        ]

    for r in plan.get("rooms") or ():
        r["rect"] = sh(r["rect"])
        if r.get("pivot"):
            r["pivot"] = [
                round(float(r["pivot"][0]) + dx, 3),
                round(float(r["pivot"][1]) + dy, 3),
            ]
        if r.get("poly"):
            r["poly"] = [
                [round(float(px) + dx, 3), round(float(py) + dy, 3)]
                for px, py in r["poly"]
            ]
    for d in plan.get("doors") or ():
        d["x"] = round(float(d.get("x", 0.0)) + dx, 3)
        d["y"] = round(float(d.get("y", 0.0)) + dy, 3)
    ent = plan.get("entrance")
    if isinstance(ent, dict) and "x" in ent and "y" in ent:
        ent["x"] = round(float(ent["x"]) + dx, 3)
        ent["y"] = round(float(ent["y"]) + dy, 3)
    for c in plan.get("courts") or ():
        if c and isinstance(c[0], (list, tuple)):
            c[:] = [[round(float(px) + dx, 3), round(float(py) + dy, 3)] for px, py in c]
        elif c:
            c[:] = sh(c)
    if plan.get("court"):
        plan["court"] = sh(plan["court"])
    for m in plan.get("massing") or ():
        if "x1" in m and "x2" in m and "y1" in m and "y2" in m:
            m["x1"] = round(float(m["x1"]) + dx, 3)
            m["x2"] = round(float(m["x2"]) + dx, 3)
            m["y1"] = round(float(m["y1"]) + dy, 3)
            m["y2"] = round(float(m["y2"]) + dy, 3)


def curtain_outline(plan: dict) -> dict | None:
    """Extract a walled plan's curtain geometry in the house-centred plan frame.

    Returns ``None`` if the plan has no ``curtain.py`` curtain rooms or wall
    blocks. Coordinates are measured relative to the house rooms' bbox centre
    so they match the unwalled plan's own ``(0, 0)`` origin directly.
    """
    if not isinstance(plan, dict):
        return None
    from shapely.geometry import Polygon, box as sbox
    from shapely.geometry.polygon import orient
    from shapely.ops import unary_union
    from db.castle_moat import wall_runs

    arch = plan.get("archetype")
    rooms = plan.get("rooms") or []
    c_rooms = [r for r in rooms if is_curtain_room(r, arch)]
    wall_blocks = [
        m for m in (plan.get("massing") or [])
        if m.get("kind") == "wall"
        and "x1" in m and "y1" in m and "x2" in m and "y2" in m
    ]
    if not c_rooms and not wall_blocks:
        return None
    if c_rooms:
        # A LOFT under a curtain tower's roof (db/castle_lofts, plan v12) is the curtain's: its key
        # names no curtain, so it is known by where it stands, over the curtain's own rooms (the
        # inner court aside: the house stands in it). Counted as the house, it moved the house's
        # centre and the whole outline with it (castle_walls_probe (i), 2026-11-21).
        c_area = unary_union([G.shape_of(r) for r in c_rooms if r.get("kind") != "inner_court"])
        c_rooms = c_rooms + [r for r in rooms if r.get("kind") == "loft"
                             and c_area.contains(G.shape_of(r).representative_point())]
    c_ids = {id(r) for r in c_rooms}

    h_rooms = [r for r in rooms if id(r) not in c_ids]
    if h_rooms:
        hb = G.bbox(
            list(G.shape_of(r).bounds) if G.has_shape(r) else r["rect"]
            for r in h_rooms
        )
        hx, hy = ((hb[0] + hb[2]) / 2.0, (hb[1] + hb[3]) / 2.0) if hb else (0.0, 0.0)
    else:
        hx, hy = 0.0, 0.0

    wall_geoms = [
        sbox(float(m["x1"]), float(m["y1"]), float(m["x2"]), float(m["y2"]))
        for m in wall_blocks
    ]
    enc_parts = [G.shape_of(r) for r in rooms if int(r.get("z", 0)) >= 0] + wall_geoms
    band_parts = [
        G.shape_of(r) for r in c_rooms if r.get("kind") != "inner_court"
    ] + wall_geoms
    if not enc_parts or not band_parts:
        return None

    try:
        enclosure = unary_union(enc_parts).buffer(0)
        band_geom = unary_union(band_parts).buffer(0)
    except Exception as exc:
        # (P4c fix e) a self-touching room ring can make GEOS throw a TopologyException
        # ("side location conflict", seen on a tier-2 hall_tower's would-be curtain): the parts
        # are made valid one by one and united again; a plan that united before is unchanged
        from shapely import make_valid
        try:
            enclosure = unary_union([make_valid(g) for g in enc_parts]).buffer(0)
            band_geom = unary_union([make_valid(g) for g in band_parts]).buffer(0)
        except Exception:
            print(f"[curtain] {plan.get('fort_id') or plan.get('seed', '')}: no curtain outline ({exc!r}); none reserved")
            return None
    if enclosure.is_empty or band_geom.is_empty:
        return None

    enc_polys = [enclosure] if enclosure.geom_type == "Polygon" else [
        g for g in getattr(enclosure, "geoms", ()) if g.geom_type == "Polygon"
    ]
    outlines: list[list[list[float]]] = []
    for p_enc in enc_polys:
        p_ccw = orient(Polygon(p_enc.exterior), 1.0)
        ring = _canonical_ring(p_ccw.exterior.coords, hx, hy)
        if len(ring) >= 3:
            outlines.append(ring)
    outlines.sort(key=lambda r: (r[0][0], r[0][1], len(r)))

    band_polys = [band_geom] if band_geom.geom_type == "Polygon" else [
        g for g in getattr(band_geom, "geoms", ()) if g.geom_type == "Polygon"
    ]
    band: list[dict] = []
    for p_b in band_polys:
        p_ccw = orient(p_b, 1.0)
        outer_r = _canonical_ring(p_ccw.exterior.coords, hx, hy)
        if len(outer_r) < 3:
            continue
        holes = []
        for hole in p_ccw.interiors:
            hr = _canonical_ring(hole.coords, hx, hy)
            if len(hr) >= 3:
                holes.append(hr)
        holes.sort(key=lambda r: (r[0][0], r[0][1], len(r)))
        band.append({"outer": outer_r, "holes": holes})
    band.sort(key=lambda b: (b["outer"][0][0], b["outer"][0][1]))

    if not outlines or not band:
        return None

    # Extract runs, tower drums, and gatehouses for `_template_ring` rendering.
    runs: list[list[float]] = []
    for (ax, ay), (bx, by), t_w, _h in wall_runs(wall_blocks):
        pa = (round(float(ax) - hx, 2), round(float(ay) - hy, 2))
        pb = (round(float(bx) - hx, 2), round(float(by) - hy, 2))
        if pa > pb:
            pa, pb = pb, pa
        runs.append([pa[0], pa[1], pb[0], pb[1], round(float(t_w), 2)])
    runs.sort()

    tower_groups: dict[str, list] = {}
    for r in c_rooms:
        if int(r.get("z", 0)) != 0:
            continue
        k_r = str(r.get("key") or "")
        is_t = (
            (k_r.startswith(("ct", "gt")) and len(k_r) >= 4 and k_r[2].isdigit())
            or (k_r.startswith("cwa") and ("_t" in k_r or "_g0" in k_r or "_g1" in k_r))
        )
        if not is_t:
            continue
        stem = k_r[:-7] if k_r.endswith("_room_0") else (k_r[:-2] if k_r.endswith("_0") else k_r)
        tower_groups.setdefault(stem, []).append(G.shape_of(r))
    towers: list[list[float]] = []
    for stem in sorted(tower_groups):
        t_shp = unary_union(tower_groups[stem]).buffer(0)
        if t_shp.is_empty:
            continue
        tb = t_shp.bounds
        diam = max(tb[2] - tb[0], tb[3] - tb[1])
        towers.append([
            round(float(t_shp.centroid.x) - hx, 2),
            round(float(t_shp.centroid.y) - hy, 2),
            round(float(diam), 2),
        ])
    towers.sort()

    gates: list[list[float]] = []
    for r in c_rooms:
        if int(r.get("z", 0)) != 0:
            continue
        if r.get("key") not in ("gate_passage", "outer_gate", "barbican_gate"):
            continue
        g_shp = G.shape_of(r)
        rx1, ry1, rx2, ry2 = r["rect"]
        gw = max(float(rx2) - float(rx1), 3.0)
        gl = max(float(ry2) - float(ry1), 4.0)
        ang = float(r.get("yaw") or 0.0) % 360.0
        gates.append([
            round(float(g_shp.centroid.x) - hx, 2),
            round(float(g_shp.centroid.y) - hy, 2),
            round(gw, 2),
            round(gl, 2),
            round(ang, 2),
        ])
    gates.sort()

    cb = band_geom.bounds
    eb = enclosure.bounds
    c_style = (plan.get("style") or {}).get("curtain") or {}
    return {
        "outlines": outlines,
        "band": band,
        "runs": runs,
        "towers": towers,
        "gates": gates,
        "bbox": [
            round(float(cb[0]) - hx, 2),
            round(float(cb[1]) - hy, 2),
            round(float(cb[2]) - hx, 2),
            round(float(cb[3]) - hy, 2),
        ],
        "enclosure_bbox": [
            round(float(eb[0]) - hx, 2),
            round(float(eb[1]) - hy, 2),
            round(float(eb[2]) - hx, 2),
            round(float(eb[3]) - hy, 2),
        ],
        "wall_thickness": float(c_style.get("thickness", WALL_T)),
        "mode": str(c_style.get("mode", "free")),
    }


def would_be_curtain(plan: dict) -> dict | None:
    """Pure helper: run the legacy walled path on a DEEP COPY of an unwalled plan
    and return its curtain geometry without mutating ``plan``."""
    import copy

    if not isinstance(plan, dict) or not plan.get("rooms"):
        return None
    cp = copy.deepcopy(plan)
    if cp.get("curtain"):
        return curtain_outline(cp)
    arch = cp.get("archetype")
    if arch in RING_ARCHES or CHANCE.get(arch) is None:
        return None
    # The curtain is wrapped round the house AS IT STOOD BEFORE ITS LOFTS (db/castle_lofts, plan v12):
    # solve_plan wraps first and lofts after, so a walled castle's wall never saw a loft, and the
    # reserved one must not either (a palace's would-be curtain grew a tower its walled twin lacks,
    # castle_walls_probe (i), 2026-11-21). The lofts stand on the house's own footprints.
    lofts = {r.get("key") for r in cp["rooms"] if r.get("kind") == "loft"}
    if lofts:
        cp["rooms"] = [r for r in cp["rooms"] if r.get("key") not in lofts]
        cp["doors"] = [d for d in cp.get("doors") or [] if d.get("a") not in lofts and d.get("b") not in lofts]

    was_mirrored = bool(cp.pop("_pre_wrap_mirror", False))
    pre_c = cp.pop("_pre_wrap_centre", None)
    cp["curtain"] = False

    if was_mirrored:
        G.mirror_x_plan(cp)
    if isinstance(pre_c, (list, tuple)) and len(pre_c) == 2:
        _shift_plan_coords(cp, float(pre_c[0]), float(pre_c[1]))
    cp["_mirror"] = was_mirrored

    from . import assemble

    def walled(c, env):
        wrap(c, c.get("seed", 0), None, envelope=env)
        if not c.get("curtain"):
            return None
        assemble.finish(c)
        return curtain_outline(c)

    if isinstance(cp.get("site"), dict):
        # (P4c A4) the reserved curtain is the outline the ground would give it, the house at
        # the grounds' centre as an unwalled keep stands; (fix e) should the shaped outline
        # throw, the legacy one is reserved instead, with a note - never a crash
        try:
            return walled(copy.deepcopy(cp), {"walled_at_birth": True, "site": cp["site"], "reserved": True})
        except Exception as exc:
            print(f"[curtain] {cp['site'].get('fort_id', '')}: the reserved curtain could not follow "
                  f"the ground ({exc!r}); the legacy outline")
    return walled(cp, {"walled_at_birth": True})
