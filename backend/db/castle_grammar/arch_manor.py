"""Archetype C — the fortified manor (tier 2).

The quadrangle's smaller, rolled cousin: ONE court of 15-22 m a side, four
ranges 6.5-7.5 m deep round it, two storeys and a cellar under the hall
range. Where ``_solve_quadrangle`` laid a fixed ring (gatehouse south, hall
north, kitchen west, chapel in the SE tower, stairs NE/SW, for ever, in every
world), this rolls the SHAPE:

* the hall range is north (p 0.5) or on a side (p 0.25 each). The service
  range follows the hall's LOW end, the lodging range takes what is left;
* the council hall sits over the hall's low end or on the range opposite;
* the chapel is a corner TOWER or a room on the lodging range's upper floor;
* the two stair towers take one diagonal of the court or the other;
* the court grows until the roster's chambers fit the upper galleries.

Three joints carry the plan and none of them may move:

**The corner belongs to the tower.** Each of the four corner cells is a
``depth x depth`` room; the ranges run ``[run0, run1]`` between them and both
sides of every abutment evaluate the SAME expression, so the faces are
float-exact (``validate_plan`` fails on a 0.05 m^2 overlap).

**A corner never touches the court** — it meets it at a point — so a stair
tower that must open onto the court is the END SLICE of a range, not a corner
cell. The corner cell beside it is what carries the upper ring across the
angle: gallery — stair — corner — gallery, all the way round.

**The servery is a corner cell**, the one between the hall's low end and the
service range: with towers at every corner, two ranges never touch each
other directly, so the hall reaches its kitchen through that cell or not at
all. That is why no stair may stand at the servery corner, and why the stair
diagonal is forced when the hall is on a side.

Essential roles are all built, so ``_waives`` is empty: a manor at tier 2
honestly has every one of them (battlements, barracks, a wall-walk and a
long gallery are tier-3 essentials and are not built here).
"""
from __future__ import annotations

import random

from db.room_catalog import CHAMBER_PREF_W

from . import budget as _budget
from .geometry import corner_drum, round_tower, shared_segment_point
from .strips import (
    GALLERY_DEPTH,
    GRAMMAR_MIN_W,
    LODGING_AREA,
    RANGE_DEPTH,
    SMALL_MIN_W,
    TOWER_APOTHEM,
    slice_run,
    spread,
    state_area,
    state_run,
)

COURT_BAND = (15.0, 22.0)     # the rolled court side, before the roster grows it
COURT_CAP = 30.0              # hard stop, well inside assemble's 40 m nav cap
DEPTH_BAND = (6.5, 7.5)       # range depth
STAIR_BAND = (3.2, 4.2)       # stair tower along its range
GATE_W = 3.4                  # the gate passage, centred on the south range
HALL_MIN = 9.0                # the great hall wants this much length
SOLAR_W = 6.4
SOLAR_MIN_W = 5.2
GARDEROBE_W = 1.9
COUNCIL_W = 9.0
CHAPEL_W = 5.0

WAIVES: tuple[str, ...] = ()


def _n_cells(avail: float, pref: float, depth_: float, min_w: float = GRAMMAR_MIN_W) -> int:
    """How many cells to cut out of ``avail`` metres of run so that none of
    them breaks the PROPORTION LAW against a range ``depth_`` deep.

    ``slice_run`` deals the run's surplus evenly over the cells, so counting
    them as ``int(avail / 4.0)`` and letting the remainder spread lays rooms
    4.3 x 8.0 in a deep range -- "too skinny", and the whole plan is thrown
    away. Now the range is as deep as 9 m this has to be computed, not
    guessed."""
    if avail < min_w:
        return 0
    n = max(1, int(avail / pref))
    ceiling = depth_ / 0.56
    while avail / n > ceiling and avail / (n + 1) >= min_w:
        n += 1
    return n

SIDE_NAME = {"N": "North", "S": "South", "E": "East", "W": "West"}
OPPOSITE_SIDE = {"N": "S", "S": "N", "E": "W", "W": "E"}
# (side, end) -> the corner cell it abuts, and back again
CORNER_AT = {("N", "hi"): "NE", ("N", "lo"): "NW",
             ("S", "hi"): "SE", ("S", "lo"): "SW",
             ("E", "hi"): "NE", ("E", "lo"): "SE",
             ("W", "hi"): "NW", ("W", "lo"): "SW"}
CORNER_SIDES = {"NE": (("N", "hi"), ("E", "hi")),
                "NW": (("N", "lo"), ("W", "hi")),
                "SE": (("S", "hi"), ("E", "lo")),
                "SW": (("S", "lo"), ("W", "lo"))}

# used when the catalog carries no tier-2 weight for a room this archetype
# knows how to seat
OPT_FALLBACK = {"larder": 0.3, "still_room": 0.3, "dairy": 0.3,
                "smithy": 0.3, "stables": 0.3, "study": 0.3}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in OPT_FALLBACK}
        return {**OPT_FALLBACK, **w}
    except Exception:
        return dict(OPT_FALLBACK)


def _filler_req() -> dict:
    """What a band lays when the roster is exhausted: a reserved guest
    chamber, never a void (the sketch showed a range with one room in it and
    open air for the rest)."""
    return {"kind": "guest_chamber", "label": None, "owners": [],
            "beds": [["Bed", 1]], "near": "lodging_range", "z": None}


def _lodging_chamber_name(req: dict, names: dict, themes: list[str], theme_i: list[int]) -> str:
    if req.get("kind") == "lodging_chamber":
        owners = req.get("owners", [])
        if len(owners) >= 2:
            from db.castle_plan import _first_name
            f1 = _first_name(names.get(owners[0], ""))
            f2 = _first_name(names.get(owners[1], ""))
            if f1 and f2:
                return f"{f1} & {f2}'s Lodging"
    from db.castle_plan import _chamber_name
    return _chamber_name(req, names, themes, theme_i)


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict in the manor's own local frame (un-centred,
    un-mirrored: ``assemble.finish`` does both). Raises ValueError when the
    court cannot seat the gate range or the hall."""
    from db.castle_plan import (GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
                                _Draft, _chamber_name, _first_name, _room_role,
                                _shared_lodging_name)

    tier = int(manifest["tier"])
    arch_tier = min(tier, 2)
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison
    fam = [c for c in chambers if c["kind"] == "canopy_chamber"]
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    lodgings = [c for c in chambers if c["kind"] == "lodging_chamber"]
    guests = [c for c in chambers if c["kind"] == "guest_chamber"]
    sundry = [c for c in chambers
              if c["kind"] not in ("canopy_chamber", "officer_chamber",
                                   "lodging_chamber", "guest_chamber")]
    if not dorms:
        # servant_dorm is a tier-2 ESSENTIAL: a manor with no servants on the
        # roster still has the room, standing ready.
        dorms = [{"kind": "servant_dorm", "label": "Servants' Dormitory",
                  "owners": [], "beds": [["Cot", 2]], "near": "kitchen", "z": None}]
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2

    # --- rolls, in a fixed order -------------------------------------------------
    mirror = rng.random() < 0.5
    hall_roll = rng.random()
    hall_side = "N" if hall_roll < 0.5 else ("E" if hall_roll < 0.75 else "W")
    council_on_hall = rng.random() < 0.55
    chapel_tower = rng.random() < 0.5
    diag = ("NE", "SW") if rng.random() < 0.5 else ("NW", "SE")
    # The servery corner can carry no stair (it is the ONLY join between the
    # hall and its kitchen), so a hall on a side FORCES the diagonal; only a
    # north hall leaves the roll its freedom, and there the roll picks which
    # side the service range takes.
    if hall_side == "E":
        diag = ("NW", "SE")
    elif hall_side == "W":
        diag = ("NE", "SW")
    servery_corner = "NW" if "NE" in diag else "NE"
    if hall_side == "N":
        service_side = "W" if servery_corner == "NW" else "E"
        hall_low = "lo" if service_side == "W" else "hi"
    else:
        service_side = "N"
        hall_low = "hi"          # the E/W hall's low end is its north end
    hall_high = "hi" if hall_low == "lo" else "lo"
    lodging_side = ({"N", "E", "W"} - {hall_side, service_side}).pop()
    council_side = hall_side if council_on_hall else OPPOSITE_SIDE[hall_side]
    far_corner = "NE" if servery_corner == "NW" else "NW"

    # one stair in the hall range at its HIGH end, one at the far end of the
    # service range; both on the rolled diagonal, neither at the servery corner
    stair_at: dict[str, str] = {}
    for corner in diag:
        for side, end in CORNER_SIDES[corner]:
            if side == "S":
                continue          # never the gate range: the gaol corner needs
            if side == hall_side and end != hall_high:
                continue          # its guard room, and the hall its low end
            if CORNER_AT[(side, end)] == servery_corner:
                continue
            stair_at[side] = end
            break
    if len(stair_at) != 2:
        raise ValueError("stair diagonal cannot be seated")
    stair_corner_of = {side: CORNER_AT[(side, end)] for side, end in stair_at.items()}

    # --- dimensions --------------------------------------------------------------
    # WEIGHTED DEPTH: the same draw, spread over the grammar's range band
    # (6.4-9.0, peak 7.4) instead of the flat metre it had
    dp = round(spread(rng.uniform(*DEPTH_BAND), DEPTH_BAND[0], DEPTH_BAND[1], RANGE_DEPTH), 2)
    st = round(rng.uniform(*STAIR_BAND), 2)
    cs = round(rng.uniform(*COURT_BAND), 2)
    chamber_depth = dp - GALLERY_DEPTH
    # THE HALL IS SIZED BY TIER (strips.STATE_ROOM_AREA). HALL_MIN 9.0 m of
    # run in a 7.4 m range is 67 m^2 and the court only grew for the roster,
    # so a manor's hall came out at 116 m^2 — smaller than two of its own
    # guest chambers. The court grows for the hall as well now.
    hall_min_len = round(max(HALL_MIN,
                             state_area("great_hall", tier, LODGING_AREA) / dp), 2)

    def band_run(cs_: float, side: str) -> float:
        return cs_ - (st if side in stair_at else 0.0)

    def state_take(side: str) -> float:
        """Upper-floor run the rooms of state eat out of this range."""
        take = 0.0
        if side == hall_side:
            take += SOLAR_W + GARDEROBE_W
        if side == council_side:
            take += COUNCIL_W
        if side == lodging_side and not chapel_tower:
            take += CHAPEL_W
        return take

    def fits(cs_: float) -> bool:
        """Can this court seat the fixed rooms, and the roster's chambers in
        the upper bands? ``slice_run`` is the honest test for the fixed runs."""
        # Gate range west: guard_room (min 2.8) + porter_lodge (min 2.8)
        if (cs_ - GATE_W) / 2.0 < 2 * SMALL_MIN_W:
            return False
        # Gate range east: at least 1 room >= SMALL_MIN_W
        if (cs_ - GATE_W) / 2.0 < SMALL_MIN_W:
            return False
        # Hall range z0: screens (2.4) + great_hall (HALL_MIN 9.0)
        hall_len = band_run(cs_, hall_side) - 2.4
        if hall_len < hall_min_len:
            return False
        # Service range z0: kitchen (6.0, min 3.4) + buttery (3.4) + pantry (3.4)
        if slice_run((0.0, band_run(cs_, service_side)), [6.0, 3.4, 3.4], GRAMMAR_MIN_W) is None:
            return False
        # Hall range z1: solar (wants 6.4, min 5.2) + garderobe (1.9) + council (9.0 if on hall)
        hall_min_needed = (SOLAR_W + GARDEROBE_W + COUNCIL_W) if council_on_hall else (SOLAR_W + GARDEROBE_W)
        if band_run(cs_, hall_side) < hall_min_needed:
            return False
        # the council hall is INDIVISIBLE (9.0 m of range) and the chambers
        # beside it are not: a range that cannot seat it AND one chamber is a
        # range the court must grow for, never one to squeeze it into
        for side in ("N", "S", "E", "W"):
            if side != hall_side and side == council_side:
                free = band_run(cs_, side) - state_take(side)
                if free < GRAMMAR_MIN_W:
                    return False
        cap = 4.0 * dp          # the four corner cells, each a chamber on z1
        for side in ("N", "S", "E", "W"):
            cap += max(0.0, band_run(cs_, side) - state_take(side))
        seated = min(len(lodgings),
                     max(0, int(band_run(cs_, lodging_side) / 4.0)) +
                     max(0, int(((cs_ - GATE_W) / 2.0 - (5.4 if bunks > 6 else 0.0)) / 4.0)))
        need = dem.chamber_run_m - seated * CHAMBER_PREF_W["lodging_chamber"]
        return cap >= need

    while not fits(cs) and cs < COURT_CAP:
        cs = round(cs + 1.0, 2)
    if not fits(cs) and ((cs - GATE_W) / 2.0 < 2 * SMALL_MIN_W
                         or band_run(cs, hall_side) - 2.4 < hall_min_len):
        raise ValueError(f"court {cs:.1f} m cannot seat the gate range and the hall")

    # Last resort when even a 30 m court will not seat the state rooms where
    # the roll put them: move the council to the range with the most free run,
    # and make the chapel a tower rather than a slice of a short range. The
    # ROLL is a preference; the indivisible room decides.
    def free_run(side: str) -> float:
        return band_run(cs, side) - state_take(side)

    if not chapel_tower and free_run(lodging_side) < GRAMMAR_MIN_W:
        chapel_tower = True
    if council_side != hall_side and free_run(council_side) < GRAMMAR_MIN_W:
        council_side = max(("N", "S", "E", "W"),
                           key=lambda s: free_run(s) + (COUNCIL_W if s == council_side else 0.0))
    if (council_side != hall_side and free_run(council_side) < GRAMMAR_MIN_W) or (council_side == hall_side and free_run(council_side) < -1e-6):
        raise ValueError(f"court {cs:.1f} m cannot seat the council hall")

    weights = _optional_weights(tier)
    opt = {k: rng.random() < p for k, p in sorted(weights.items())}

    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.5,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    # --- the frame ---------------------------------------------------------------
    run0, run1 = -cs / 2.0, cs / 2.0
    h = cs / 2.0 + dp
    court = [run0, run0, run1, run1]

    def band(side: str, u0: float, u1: float, v0: float, v1: float):
        """A range box: ``u`` runs along the range (x for N/S, y for E/W),
        ``v`` is measured from the COURT face outward."""
        if side == "N":
            return (u0, run1 + v0, u1, run1 + v1)
        if side == "S":
            return (u0, run0 - v1, u1, run0 - v0)
        if side == "E":
            return (run1 + v0, u0, run1 + v1, u1)
        return (run0 - v1, u0, run0 - v0, u1)

    CORNER_RECT = {"NE": (run1, run1, h, h), "NW": (-h, run1, run0, h),
                   "SE": (run1, -h, h, run0), "SW": (-h, -h, run0, run0)}
    is_round = (style["tower_shape"] == "round")
    corner_shapes = {}
    if is_round:
        drum_apothem = round(spread(rng.uniform(0.7, 0.9), 0.7, 0.9, TOWER_APOTHEM), 2)
        for corner, sq in CORNER_RECT.items():
            corner_shapes[corner] = corner_drum(sq, corner, drum_apothem)

    def run_of(side: str) -> tuple[float, float]:
        u0, u1 = run0, run1
        if stair_at.get(side) == "lo":
            u0 = run0 + st
        elif stair_at.get(side) == "hi":
            u1 = run1 - st
        return u0, u1

    def stair_span(side: str) -> tuple[float, float]:
        return (run0, run0 + st) if stair_at[side] == "lo" else (run1 - st, run1)

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]
    z0_end: dict[tuple[str, str], str] = {}
    z1_end: dict[tuple[str, str], str] = {}
    court_doors: list[str] = []

    # the chamber pool, in the order the quadrangle deals it
    pool = list(fam) + list(sundry) + list(officers) + list(dorms) + \
        list(lodgings) + list(guests)

    def pull(prefer: tuple[str, ...] = (), fallback: bool = True) -> dict | None:
        for p in prefer:
            for i, r in enumerate(pool):
                if r["kind"] == p:
                    return pool.pop(i)
        return (pool.pop(0) if pool else None) if fallback else None

    # --- the court ---------------------------------------------------------------
    d.room("courtyard", "Courtyard", 0, tuple(court), "courtyard", "none", fancy=1)
    plan_courts = [list(court)]

    # --- the stair towers --------------------------------------------------------
    for side, end in sorted(stair_at.items()):
        corner = stair_corner_of[side]
        u0, u1 = stair_span(side)
        rect = band(side, u0, u1, 0.0, dp)
        for z in (0, 1):
            d.room(f"stair_{corner}_{z}", "Stairs", z, rect, "stairs", "none")
        d.stairs.append([f"stair_{corner}_0", f"stair_{corner}_1"])
        d.door(f"stair_{corner}_0", "courtyard")
        z0_end[(side, end)] = f"stair_{corner}_0"
        z1_end[(side, end)] = f"stair_{corner}_1"

    # --- z -1: the cellar under the hall range -----------------------------------
    hall_stair_corner = stair_corner_of[hall_side]
    hs0, hs1 = stair_span(hall_side)
    d.room(f"stair_{hall_stair_corner}_-1", "Stairs", -1,
           band(hall_side, hs0, hs1, 0.0, dp), "stairs", "none")
    d.stairs.append([f"stair_{hall_stair_corner}_-1", f"stair_{hall_stair_corner}_0"])
    cellar_len = min(8.0, cs - st - 1.0)
    if stair_at[hall_side] == "lo":
        c0, c1 = hs1, hs1 + cellar_len
    else:
        c0, c1 = hs0 - cellar_len, hs0
    d.room("undercroft", "Undercroft Stores", -1, band(hall_side, c0, c1, 0.0, dp),
           "undercroft", "none")
    d.door("undercroft", f"stair_{hall_stair_corner}_-1")

    # --- z 0 · the gate range (always south) -------------------------------------
    gy = band("S", 0.0, 0.0, 0.0, dp)          # only the v-extent is wanted
    d.room("gate_passage", "Gate Passage", 0, band("S", -GATE_W / 2, GATE_W / 2, 0.0, dp),
           "gate_passage", "none")
    court_doors.append("gate_passage")
    west = slice_run((run0, -GATE_W / 2), [3.4, 3.0], SMALL_MIN_W)
    if west is None:
        raise ValueError("gate range cannot seat the guard room and the porter")
    for (key, name, kind), (u0, u1) in zip(
            (("guard_room", "Guard Room", "guard_room"),
             ("porter_lodge", "Porter's Lodge", "porter_lodge")), west):
        d.room(key, name, 0, band("S", u0, u1, 0.0, dp), kind, "both",
               beds=[("Bunk Bed", bunks)] if (key == "guard_room" and bunks and not
                                              bunks > 6) else (),
               owners=garrison if (key == "guard_room" and bunks and not bunks > 6) else (),
               privacy=1)
        court_doors.append(key)
    z0_end[("S", "lo")] = "guard_room"
    d.door("guard_room", "porter_lodge")
    d.door("porter_lodge", "gate_passage")

    east_wants: list[tuple[str, str, str, float]] = []
    if bunks > 6:
        east_wants.append(("barracks", "Barracks", "barracks", 5.4))
    east_avail = run1 - GATE_W / 2
    lodge_w = max(4.0, round(0.58 * dp, 2))   # a cell in a range this deep
    n_cells = _n_cells(east_avail - sum(w[3] for w in east_wants), lodge_w, dp)
    for i in range(n_cells):
        east_wants.append((f"lodge_s_{i}", "", "lodging", lodge_w))
    if not east_wants:
        east_wants.append(("cart_house", "Cart House", "undercroft", 3.0))
    east = slice_run((GATE_W / 2, run1), [w[3] for w in east_wants], GRAMMAR_MIN_W)
    while east is None and len(east_wants) > 1:
        east_wants.pop()
        east = slice_run((GATE_W / 2, run1), [w[3] for w in east_wants], GRAMMAR_MIN_W)
    if east is None:
        raise ValueError("gate range cannot seat its east side")
    for (key, name, kind, _), (u0, u1) in zip(east_wants, east):
        rect = band("S", u0, u1, 0.0, dp)
        if kind == "lodging":
            req = pull(("lodging_chamber",), fallback=False)
            if not req:
                req = _filler_req()
                d.room(key, _chamber_name(req, names, themes, theme_i), 0, rect,
                       "guest_chamber", "both", beds=[("Bed", 1)], reserved=True,
                       privacy=2)
            else:
                beds = [tuple(b) for b in req.get("beds", [["Bed", 1]])]
                owners = req.get("owners", [])
                cradles = int(req.get("cradles", 0) or 0)
                d.room(key, _lodging_chamber_name(req, names, themes, theme_i), 0, rect, "lodging",
                       "both", beds=beds, owners=owners, privacy=2, cradles=cradles)
        elif key == "barracks":
            d.room(key, name, 0, rect, kind, "both",
                   beds=[("Bunk Bed", bunks)], owners=garrison, privacy=1)
        else:
            d.room(key, name, 0, rect, kind, "both")
        court_doors.append(key)
    d.door("gate_passage", east_wants[0][0])
    for a, b in zip(east_wants, east_wants[1:]):
        d.door(a[0], b[0])
    z0_end[("S", "hi")] = east_wants[-1][0]

    # --- z 0 · the hall range ----------------------------------------------------
    hu0, hu1 = run_of(hall_side)
    screens_w = 2.4
    if hall_low == "lo":
        s0, s1 = hu0, hu0 + screens_w
        g0, g1 = s1, hu1
    else:
        s0, s1 = hu1 - screens_w, hu1
        g0, g1 = hu0, s0
    d.room("screens", "Screens Passage", 0, band(hall_side, s0, s1, 0.0, dp),
           "mural_passage", "none")
    d.room("great_hall", "Great Hall", 0, band(hall_side, g0, g1, 0.0, dp),
           "great_hall", "both", fancy=2)
    court_doors.extend(("screens", "great_hall"))
    d.door("great_hall", "screens")
    z0_end[(hall_side, hall_low)] = "screens"
    z0_end[(hall_side, hall_high)] = "great_hall"
    if stair_at.get(hall_side) == hall_high:
        z0_end[(hall_side, hall_high)] = f"stair_{hall_stair_corner}_0"
        d.door("great_hall", f"stair_{hall_stair_corner}_0")

    # --- z 0 · the service range -------------------------------------------------
    su0, su1 = run_of(service_side)
    service_end = "hi" if CORNER_AT[(service_side, "hi")] == servery_corner else "lo"
    serv_wants = [("kitchen", "Kitchen", "kitchen", 6.0),
                  ("buttery", "Buttery", "buttery", 3.4),
                  ("pantry", "Pantry", "pantry", 3.4)]
    for key, name, kind in (("larder", "Larder", "larder"),
                            ("still_room", "Still Room", "still_room"),
                            ("dairy", "Dairy", "dairy")):
        if opt.get(key):
            serv_wants.append((key, name, kind, 3.4))
    spans = slice_run((su0, su1), [w[3] for w in serv_wants], GRAMMAR_MIN_W)
    while spans is None and len(serv_wants) > 3:
        serv_wants.pop()
        spans = slice_run((su0, su1), [w[3] for w in serv_wants], GRAMMAR_MIN_W)
    if spans is None:
        raise ValueError("service range too short for its kitchen suite")
    ordered = list(zip(serv_wants, spans))
    if service_end == "hi":            # the kitchen sits against the servery
        ordered = list(zip(serv_wants, list(reversed(spans))))
        ordered = [(w, s) for w, s in zip(serv_wants, list(reversed(spans)))]
    chain = []
    for (key, name, kind, _), (u0, u1) in ordered:
        d.room(key, name, 0, band(service_side, u0, u1, 0.0, dp), kind, "both")
        court_doors.append(key)
        chain.append((key, u0))
    chain.sort(key=lambda kv: kv[1])
    for a, b in zip(chain, chain[1:]):
        d.door(a[0], b[0])
    z0_end[(service_side, "lo")] = chain[0][0]
    z0_end[(service_side, "hi")] = chain[-1][0]
    if service_side in stair_at:
        key = f"stair_{stair_corner_of[service_side]}_0"
        z0_end[(service_side, stair_at[service_side])] = key
        d.door(key, chain[0][0] if stair_at[service_side] == "lo" else chain[-1][0])

    # --- z 0 · the lodging range -------------------------------------------------
    lu0, lu1 = run_of(lodging_side)
    lodge_wants: list[tuple[str, str, str, float]] = []
    if opt.get("stables"):
        lodge_wants.append(("stable", "Stable", "stables", 5.0))
    if opt.get("smithy"):
        lodge_wants.append(("smithy", "Smithy", "smithy", 4.0))
    remain = (lu1 - lu0) - sum(w[3] for w in lodge_wants)
    lodge_w = max(4.0, round(0.58 * dp, 2))
    n_lodge = max(1 if not lodge_wants else 0, _n_cells(remain, lodge_w, dp))
    for i in range(n_lodge):
        lodge_wants.append((f"lodge_{i}", "", "lodging", lodge_w))
    spans = slice_run((lu0, lu1), [w[3] for w in lodge_wants], GRAMMAR_MIN_W)
    while spans is None and len(lodge_wants) > 1:
        lodge_wants.pop()
        spans = slice_run((lu0, lu1), [w[3] for w in lodge_wants], GRAMMAR_MIN_W)
    if spans is None:
        raise ValueError("lodging range too short")
    lodge_chain = []
    for (key, name, kind, _), (u0, u1) in zip(lodge_wants, spans):
        rect = band(lodging_side, u0, u1, 0.0, dp)
        if kind == "lodging":
            req = pull(("lodging_chamber",), fallback=False)
            if not req:
                req = _filler_req()
                d.room(key, _chamber_name(req, names, themes, theme_i), 0, rect,
                       "guest_chamber", "both", beds=[("Bed", 1)], reserved=True,
                       privacy=2)
            else:
                beds = [tuple(b) for b in req.get("beds", [["Bed", 1]])]
                owners = req.get("owners", [])
                cradles = int(req.get("cradles", 0) or 0)
                d.room(key, _lodging_chamber_name(req, names, themes, theme_i), 0, rect, "lodging",
                       "both", beds=beds, owners=owners, privacy=2, cradles=cradles)
        else:
            d.room(key, name, 0, rect, kind, "both")
        court_doors.append(key)
        lodge_chain.append(key)
    z0_end[(lodging_side, "lo")] = lodge_chain[0]
    z0_end[(lodging_side, "hi")] = lodge_chain[-1]

    # --- z 0 · the corner cells ---------------------------------------------------
    corner_z0 = {"SW": ("gaol", "Gaol", "gaol", 2),
                 "SE": ("armoury", "Armoury", "armoury", 0),
                 servery_corner: ("servery", "Servery", "servery", 0)}
    if chapel_tower:
        corner_z0[far_corner] = ("chapel", "Chapel", "chapel", 0)
    else:
        corner_z0[far_corner] = ("well_chamber", "Well Chamber", "well_chamber", 0)
    for corner, (key, name, kind, priv) in sorted(corner_z0.items()):
        if is_round:
            poly, rect, _ = corner_shapes[corner]
            r = d.room(key, name, 0, rect, kind,
                       "none" if kind == "gaol" else "outer", privacy=priv,
                       fancy=1 if kind == "chapel" else 0)
            r["poly"] = poly
        else:
            d.room(key, name, 0, CORNER_RECT[corner], kind,
                   "none" if kind == "gaol" else "outer", privacy=priv,
                   fancy=1 if kind == "chapel" else 0)
        for side, end in CORNER_SIDES[corner]:
            other = z0_end.get((side, end))
            if other is None or other == key:
                continue
            if key == "gaol":
                d.door(other, key, locked=True, dc=15, kind="gate")
            else:
                d.door(other, key)

    for key in court_doors:
        d.door("courtyard", key)

    # --- z 1 · the galleries ------------------------------------------------------
    for side in ("N", "S", "E", "W"):
        u0, u1 = run_of(side)
        gkey = f"gal_{side}"
        d.room(gkey, f"{SIDE_NAME[side]} Gallery", 1,
               band(side, u0, u1, 0.0, GALLERY_DEPTH), "mural_passage", "court")
        for end in ("lo", "hi"):
            z1_end.setdefault((side, end), gkey)
        if side in stair_at:
            d.door(gkey, f"stair_{stair_corner_of[side]}_1")

    def fill_band(side: str, prefix: str, u0: float, u1: float,
                  prefer: tuple[str, ...]) -> None:
        """Deal the pool along a range's upper OUTER band; every chamber opens
        onto that range's gallery. What the roster does not fill, reserved
        guest chambers do."""
        avail = u1 - u0
        if avail < GRAMMAR_MIN_W - 1e-6:
            return

        chosen_reqs: list[dict] = []
        chosen_wants: list[float] = []

        while True:
            req = pull(prefer)
            synthetic = False
            if req is None:
                if side == service_side and not any(
                        r["kind"] == "servant_dorm"
                        for r in d.rooms + [{"kind": _room_role(rq["kind"])} for rq in chosen_reqs]):
                    req = {"kind": "servant_dorm", "label": "Servants' Dormitory",
                           "owners": [], "beds": [["Cot", 2]], "near": "kitchen", "z": None}
                    synthetic = True
                else:
                    req = _filler_req()
                    synthetic = True
            w = CHAMBER_PREF_W.get(req["kind"], 4.0)
            test_wants = chosen_wants + [w]
            test_spans = slice_run((u0, u1), test_wants, GRAMMAR_MIN_W)
            if test_spans is not None:
                chosen_reqs.append(req)
                chosen_wants.append(w)
            else:
                if not synthetic:
                    pool.insert(0, req)
                break

        if not chosen_reqs:
            return

        spans = slice_run((u0, u1), chosen_wants, GRAMMAR_MIN_W)
        if spans is None:
            return

        gkey = f"gal_{side}"
        for n, (req, (span_u0, span_u1)) in enumerate(zip(chosen_reqs, spans)):
            key = f"{prefix}_{n}"
            privacy = 3 if req["kind"] == "canopy_chamber" else (
                1 if req["kind"] == "servant_dorm" else 2)
            d.room(key, _lodging_chamber_name(req, names, themes, theme_i), 1,
                   band(side, span_u0, span_u1, GALLERY_DEPTH, dp),
                   _room_role(req["kind"]), "outer",
                   beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                   cradles=req.get("cradles", 0),
                   reserved=(req["kind"] in ("guest_chamber", "servant_dorm") and not req["owners"]),
                   privacy=privacy,
                   fancy=2 if req["kind"] == "canopy_chamber" else 1)
            d.door(gkey, key)

    # the hall range: solar and garderobe over the high end, council over the low
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    hu0, hu1 = run_of(hall_side)
    has_council = (council_side == hall_side)

    if hall_high == "hi":
        if has_council:
            council_span = (hu0, hu0 + COUNCIL_W)
            avail = hu1 - council_span[1]
            rem = avail - (SOLAR_W + GARDEROBE_W)
            if rem < GRAMMAR_MIN_W:
                gard_span = (council_span[1], council_span[1] + GARDEROBE_W)
                solar_span = (gard_span[1], hu1)
                mid = None
            else:
                solar_span = (hu1 - SOLAR_W, hu1)
                gard_span = (solar_span[0] - GARDEROBE_W, solar_span[0])
                mid = (council_span[1], gard_span[0])
        else:
            avail = hu1 - hu0
            rem = avail - (SOLAR_W + GARDEROBE_W)
            if rem < GRAMMAR_MIN_W:
                gard_span = (hu0, hu0 + GARDEROBE_W)
                solar_span = (gard_span[1], hu1)
                mid = None
            else:
                solar_span = (hu1 - SOLAR_W, hu1)
                gard_span = (solar_span[0] - GARDEROBE_W, solar_span[0])
                mid = (hu0, gard_span[0])
    else:  # hall_high == "lo"
        if has_council:
            council_span = (hu1 - COUNCIL_W, hu1)
            avail = council_span[0] - hu0
            rem = avail - (SOLAR_W + GARDEROBE_W)
            if rem < GRAMMAR_MIN_W:
                gard_span = (council_span[0] - GARDEROBE_W, council_span[0])
                solar_span = (hu0, gard_span[0])
                mid = None
            else:
                solar_span = (hu0, hu0 + SOLAR_W)
                gard_span = (solar_span[1], solar_span[1] + GARDEROBE_W)
                mid = (gard_span[1], council_span[0])
        else:
            avail = hu1 - hu0
            rem = avail - (SOLAR_W + GARDEROBE_W)
            if rem < GRAMMAR_MIN_W:
                gard_span = (hu1 - GARDEROBE_W, hu1)
                solar_span = (hu0, gard_span[0])
                mid = None
            else:
                solar_span = (hu0, hu0 + SOLAR_W)
                gard_span = (solar_span[1], solar_span[1] + GARDEROBE_W)
                mid = (gard_span[1], hu1)

    d.room("solar", solar_name, 1, band(hall_side, solar_span[0], solar_span[1],
                                        GALLERY_DEPTH, dp),
           "family_chamber", "outer", beds=lord_beds, owners=lord_owners,
           privacy=3, fancy=2, cradles=lord_cradles)
    d.room("garderobe", "Garderobe", 1,
           band(hall_side, gard_span[0], gard_span[1], GALLERY_DEPTH, dp),
           "garderobe", "none")
    d.door(f"gal_{hall_side}", "solar")
    d.door(f"gal_{hall_side}", "garderobe")

    if has_council:
        d.room("council", "The Council Hall", 1,
               band(hall_side, council_span[0], council_span[1], GALLERY_DEPTH, dp),
               "council", "outer", fancy=2)
        d.door(f"gal_{hall_side}", "council")

    # the service range is dealt FIRST: the servants' dormitory is a tier-2
    # essential and the hall range's spare bays are not
    # the service range: dorms and officers over the kitchen
    su0, su1 = run_of(service_side)
    if council_side == service_side:
        council_span = (su1 - COUNCIL_W, su1)
        d.room("council", "The Council Hall", 1,
               band(service_side, council_span[0], council_span[1], GALLERY_DEPTH, dp),
               "council", "outer", fancy=2)
        d.door(f"gal_{service_side}", "council")
        su1 = council_span[0]
    fill_band(service_side, "serv1", su0, su1, ("servant_dorm", "officer_chamber"))
    if mid is not None and mid[1] - mid[0] >= GRAMMAR_MIN_W:
        fill_band(hall_side, "hall1", mid[0], mid[1], ("canopy_chamber",))

    # the lodging range: guests, and the chapel when it is not a tower
    lu0, lu1 = run_of(lodging_side)
    if council_side == lodging_side:
        council_span = (lu1 - COUNCIL_W, lu1)
        d.room("council", "The Council Hall", 1,
               band(lodging_side, council_span[0], council_span[1], GALLERY_DEPTH, dp),
               "council", "outer", fancy=2)
        d.door(f"gal_{lodging_side}", "council")
        lu1 = council_span[0]
    if not chapel_tower:
        d.room("chapel", "Chapel", 1,
               band(lodging_side, lu1 - CHAPEL_W, lu1, GALLERY_DEPTH, dp),
               "chapel", "outer", fancy=1)
        d.door(f"gal_{lodging_side}", "chapel")
        lu1 -= CHAPEL_W
    fill_band(lodging_side, "lodge1", lu0, lu1, ("canopy_chamber", "guest_chamber"))

    # the gate range: lodgings and guests over the gatehouse
    gu0, gu1 = run_of("S")
    if council_side == "S":
        council_span = (gu1 - COUNCIL_W, gu1)
        d.room("council", "The Council Hall", 1,
               band("S", council_span[0], council_span[1], GALLERY_DEPTH, dp),
               "council", "outer", fancy=2)
        d.door("gal_S", "council")
        gu1 = council_span[0]
    fill_band("S", "gate1", gu0, gu1, ("lodging_chamber", "guest_chamber"))

    # --- z 1 · the corner chambers, which carry the ring round every angle ---------
    for corner in ("NE", "NW", "SE", "SW"):
        req = pull(("guest_chamber", "officer_chamber")) or _filler_req()
        key = f"tower_{corner}"
        if is_round:
            poly, rect, _ = corner_shapes[corner]
            r = d.room(key, _lodging_chamber_name(req, names, themes, theme_i), 1,
                       rect, _room_role(req["kind"]), "outer",
                       beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                       cradles=req.get("cradles", 0),
                       reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                       privacy=2, fancy=1)
            r["poly"] = poly
            for other in d.rooms:
                if other["z"] == 1 and other["key"] != key and not other["key"].startswith("tower_"):
                    if shared_segment_point(r, other, min_span=0.9):
                        d.door(key, other["key"])
        else:
            d.room(key, _lodging_chamber_name(req, names, themes, theme_i), 1,
                   CORNER_RECT[corner], _room_role(req["kind"]), "outer",
                   beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                   cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=2, fancy=1)
            for side, end in CORNER_SIDES[corner]:
                d.door(key, z1_end[(side, end)])

    # --- the faith names the holy room -------------------------------------------
    if faith_id:
        try:
            from db import religion_catalog as _cat
            d.by_key["chapel"]["name"] = _cat.castle_chapel_name(faith_id)
        except Exception:
            pass
    if "haunted_tower" in style["quirks"] and "armoury" in d.by_key:
        d.by_key["armoury"]["name"] = "The Haunted Tower"

    # --- pallets & spill (the tower keep's rules, unchanged) ----------------------
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") \
                else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
    spilled_owners = []
    for req in pool:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req["owners"])
    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    from db.castle_plan import house_spilled_nobles
    spilled_owners = house_spilled_nobles(d, spilled_owners, manifest)
    if spilled_owners:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Cot" if dorm_rooms else "Straw Pallet",
                               len(spilled_owners)])
        target["owner_cids"].extend(spilled_owners)

    # --- massing -------------------------------------------------------------------
    massing = []
    for side in ("N", "S", "E", "W"):
        x1, y1, x2, y2 = band(side, run0, run1, 0.0, dp)
        massing.append({"kind": "range", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                        "h": 7.8, "roof": "gable"})
    shape = "cyl" if style["tower_shape"] == "round" else "box"
    for corner in ("NE", "NW", "SE", "SW"):
        if is_round:
            _poly, _rect, (x1, y1, x2, y2) = corner_shapes[corner]
        else:
            x1, y1, x2, y2 = CORNER_RECT[corner]
        massing.append({"kind": "tower", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                        "h": 11.2, "roof": "merlons", "shape": shape})
    massing.append({"kind": "gate", "x1": -GATE_W / 2 - 0.7, "y1": -h - 2.6,
                    "x2": GATE_W / 2 + 0.7, "y2": -h + 0.4, "h": 9.4,
                    "roof": "merlons"})

    return {
        "version": PLAN_VERSION, "fort_id": fort_id, "seed": seed, "tier": tier,
        "arch_tier": arch_tier, "archetype": "manor", "storeys": 2,
        "width": 2 * h, "length": 2 * h,
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],   # assemble.finish pads by footprint
        "style": style, "massing": massing, "courts": plan_courts,
        "rooms": d.rooms, "doors": d.doors, "stairs": d.stairs,
        "entrance": {"room": "gate_passage", "x": 0.0, "y": -h},
        "_mirror": mirror,
        "_waives": list(WAIVES),
    }
