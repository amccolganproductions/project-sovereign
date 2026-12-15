"""Archetype F — the double court (tier 3).

Two courts in line north-south, each <= 40 m a side (within the nav cap),
separated by a CROSS-RANGE.

Storey preference 2 (long ranges, full-size courts) or 3 (z2 chamber floors,
smaller courts).

Structure:
* OUTER COURT (south):
  - Court room: key "courtyard", name "Courtyard", kind courtyard, z 0, windows "none".
  - GATE RANGE on the south:
    * gate_passage (key "gate_passage", name "Gate Passage", ENTRANCE at plan's south edge)
    * porter_lodge (key "porter_lodge", name "Porter's Lodge")
    * guard_room (key "guard_room", name "Guard Room", garrison bunks)
    * gaol (key "gaol", name "Gaol", locked gate door dc 15 off guard room)
    * barracks (key "barracks", name "Garrison Barracks", garrison bunks)
  - SIDE RANGES (West & East):
    * stables (kind stables, "Stables", by catalog weight, else lodgings)
    * smithy (optional, kind smithy, "Smithy")
    * lodging cells z0
    * lodgings / guests on z1 off 2.2 m galleries
    * wardrobe (key "wardrobe", name "Wardrobe", kind wardrobe, z 0)
    * counting (key "counting", name "Counting House", kind counting, z 0)
  - Two stacked stair towers at the outer court's south corners (SW and SE).

* CROSS-RANGE between the courts:
  - An INNER GATE passage in the middle (kind mural_passage, key "inner_gate",
    name "Inner Gate") joining the two courts;
  - CHAPEL (key "chapel", name "Chapel") on one side at z0;
  - ARMOURY (key "armoury", name "Armoury") on the other at z0;
  - z1 over the cross-range:
    * COUNCIL HALL (key council, name "The Council Hall")
    * WAR ROOM (key war_room, name "War Room")
    reached from the inner court's galleries.

* INNER COURT (north):
  - Court room: key "inner_court", name "Inner Court", kind inner_court, z 0, windows "none".
  - HALL RANGE on the north:
    * screens (key "screens", name "Screens Passage", kind mural_passage)
    * GREAT HALL (key great_hall, name "Great Hall", kind great_hall, >= 150 m^2)
    * servery (key "servery", name "Servery", kind servery)
    * z1 over hall's high end:
      SOLAR (key solar, kind family_chamber, f"{lord}'s Solar")
      + garderobe (key "garderobe_solar", name "Garderobe")
      + withdrawing_chamber (optional, key "withdrawing", name "The Withdrawing Chamber")
  - SIDE RANGES (West & East):
    * LONG GALLERY (key "long_gallery", kind long_gallery, name "Long Gallery", 4 m deep)
      along one side range's z1 court side;
    * The other side range: officers and guests over lodgings;
  - Two stacked stair towers at the inner court's north corners (NW and NE).

* KITCHEN COURT (kind kitchen_court, name "Service Court", 10-14 m):
  Behind the hall's low end, outside the inner court's ring, ringed by kitchen
  (key "kitchen"), buttery, pantry, larder, and by weight optional service rooms
  (bakehouse, brewhouse, still_room, dairy, laundry, servants_hall);
  z1 over the kitchen ring: servant dorms (ALWAYS at least one "Servants' Dormitory",
  kind servant_dorm).
  If the roll makes the plan too wide, kitchen rooms are placed in the service side
  range and the kitchen court is skipped.

* UNDERCROFT z -1:
  Under the hall range with wine_cellar ("Wine Cellar") via a stacked stair.

* BATTLEMENTS:
  "South Walk" band (kind battlements) over the gate range at z2 from SE stair tower
  at s_pref 2; waived with reason when s_pref is 3.

ROLLS in a fixed order from rng:
  1. mirror: rng.random() < 0.5
  2. s_pref: rng.choice((2, 2, 3))
  3. court sizes: w_court, l_outer, l_inner, and range depths
  4. which side gets the long gallery: rng.choice(("W", "E"))
  5. stables/smithy/optional rooms: drawn by weights in sorted order
  6. kitchen court or not: rng.random() < 0.65
  7. style: tint, moat, tower_shape, quirks, faith (as arch_tower)

WAIVES:
  - battlements: waived when s_pref is 3 (three-storey ranges form the defensive curtain).
"""
from __future__ import annotations

import random
from typing import Any

from db.room_catalog import CHAMBER_PREF_W

from . import budget as _budget
from . import tower_rooms
from .geometry import corner_drum, round_tower, shared_segment_point
from .strips import (
    GALLERY_DEPTH,
    GRAMMAR_MIN_W,
    LODGING_AREA,
    SMALL_MIN_W,
    TOWER_APOTHEM,
    slice_run,
    spread,
    state_area,
    state_run,
)


def _n_lodge(span: float, depth_: float, pref: float = 4.0,
             min_w: float = GRAMMAR_MIN_W) -> int:
    """How many lodging cells to cut out of ``span`` against a range
    ``depth_`` deep. ``slice_run`` deals the surplus evenly, so counting them
    as ``int(span / 4.0)`` laid 4.1 x 7.8 rooms -- "too skinny" under the
    proportion law, and the whole plan thrown away (seed 9 at tier 3)."""
    if span < min_w:
        return 0
    floor_w = max(min_w, 0.57 * depth_)     # the proportion law's minimum width
    ceiling_w = depth_ / 0.56                # and its maximum
    n = max(1, int(span / max(pref, floor_w)))
    while span / n > ceiling_w and span / (n + 1) >= floor_w:
        n += 1
    while n > 1 and span / n < floor_w:
        n -= 1
    return n

BAND = (2, 3)
COURT_MIN = 20.0
COURT_MAX = 40.0          # nav cap: assemble.audit fails a court over 40 m
HALL_MIN_AREA = 150.0     # F_min at tier 3
GATE_W = 3.6
SCREENS_W = 2.6
LONG_GALLERY_DEPTH = 4.0

DEFAULT_OPTIONAL = {
    "bakehouse": 0.55,
    "brewhouse": 0.5,
    "dairy": 0.6,
    "kennels": 0.35,
    "laundry": 0.5,
    "muniment_room": 0.35,
    "servants_hall": 0.5,
    "smithy": 0.5,
    "stables": 0.6,
    "steward_room": 0.5,
    "still_room": 0.5,
    "study": 0.4,
    "treasury": 0.35,
    "withdrawing_chamber": 0.5,
}

STORE_NAMES = (
    "Wood Store", "Salting House", "Chandlery", "Fish House",
    "Poultry House", "Dry Store", "Coal House", "Wax House",
)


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


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict in the double court's local frame (un-mirrored, un-centred;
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
    arch_tier = min(tier, 3)
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison
    dorms = list(dorms)

    if not dorms:
        # servant_dorm is an essential requirement at tier 3
        dorms = [{
            "kind": "servant_dorm",
            "label": "Servants' Dormitory",
            "owners": [],
            "beds": [["Cot", 2]],
            "near": "kitchen",
            "z": None,
        }]
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2

    lord_name = _first_name(names.get(lord_req["owners"][0])) if lord_req and lord_req.get("owners") else None

    # --- 1. ROLLS in strict fixed order --------------------------------------
    mirror = rng.random() < 0.5
    s_pref = rng.choice((2, 2, 3))

    # Court dimensions & depths
    if s_pref == 3:
        w_court = round(rng.uniform(21.0, 25.0), 1)
        l_outer = round(rng.uniform(19.0, 24.0), 1)
        l_inner = round(rng.uniform(20.0, 25.0), 1)
    else:
        w_court = round(rng.uniform(24.0, 29.0), 1)
        l_outer = round(rng.uniform(22.0, 27.0), 1)
        l_inner = round(rng.uniform(23.0, 28.0), 1)

    d_gate = round(rng.uniform(7.2, 8.0), 1)
    d_cross = round(rng.uniform(7.6, 8.4), 1)
    d_hall = round(rng.uniform(8.4, 9.0), 1)
    d_west = round(rng.uniform(7.2, 8.0), 1)
    d_east = round(rng.uniform(7.2, 8.0), 1)

    # 4. which side gets the long gallery
    lg_side = rng.choice(("W", "E"))

    # 5. stables/smithy/optional rooms drawn by weights
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights.get(k, 0.5) for k in sorted(weights.keys())}

    # 6. kitchen court or not
    kc_roll = rng.random() < 0.65
    kc_w = round(rng.uniform(10.0, 13.0), 1)
    d_kc = 4.2
    servery_l = 4.8
    kc_l = round(max(rng.uniform(10.0, 13.0), servery_l + 4.0), 1)

    # Check width limit: if total width would exceed 58 m, skip kitchen court
    # (service court attached to the west adds kc_w + 2*d_kc)
    total_w_with_kc = (kc_w + 2 * d_kc) + d_west + w_court + d_east
    if total_w_with_kc > 58.0 or not kc_roll:
        has_kc = False
        # Log line required by contract
        kc_log = "skipped kitchen court (plan too wide / rolled false); kitchen in service range"
    else:
        has_kc = True
        kc_log = f"kitchen court built (Service Court {kc_w}x{kc_l} m)"

    # 7. style
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.35,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2)) if rng.random() < p],
        "faith": faith_id,
    }
    is_round = (style["tower_shape"] == "round")

    # Ensure Great Hall area >= 150 m^2: (w_court - SCREENS_W) * d_hall >= 150
    needed_hall_w = state_area("great_hall", tier, LODGING_AREA) / d_hall
    if (w_court - SCREENS_W) < needed_hall_w:
        w_court = round(needed_hall_w + SCREENS_W + 0.5, 1)

    # Ensure w_court is wide enough for the gate range east span (guard room + gaol + barracks)
    # and upper hall range chambers (solar + garderobe + withdrawing + chambers)
    w_court = round(max(w_court, 25.0), 1)

    # Ensure range depth on the Long Gallery side leaves room for chambers >= GRAMMAR_MIN_W
    if lg_side == "W":
        d_west = max(d_west, 7.6)
    else:
        d_east = max(d_east, 7.6)

    # Grow court lengths if chamber demand requires more run at s_pref
    # At s_pref 2, all chambers must fit on z1
    # At s_pref 3, chambers can span z1 and z2
    floors_available = 1 if s_pref == 2 else 2
    chamber_run_needed = dem.chamber_run_m
    run_per_floor = l_outer * 2 + l_inner * (1.0 if lg_side == "E" else 1.5)
    while (run_per_floor * floors_available < chamber_run_needed
           and l_outer < 36.0 and l_inner < 36.0):
        l_outer = round(min(36.0, l_outer + 2.0), 1)
        l_inner = round(min(36.0, l_inner + 2.0), 1)
        run_per_floor = l_outer * 2 + l_inner * 1.5

    # --- Coordinates and Frame Setup -----------------------------------------
    # North (+y), South (-y), East (+x), West (-x)
    # Origin at south-most edge of main complex
    x_w = 0.0
    x_e = w_court
    x_mid = round(w_court / 2.0, 3)

    y_gate_s = 0.0
    y_gate_n = d_gate
    y_outer_s = y_gate_n
    y_outer_n = round(y_outer_s + l_outer, 3)
    y_cross_s = y_outer_n
    y_cross_n = round(y_cross_s + d_cross, 3)
    y_inner_s = y_cross_n
    y_inner_n = round(y_inner_s + l_inner, 3)
    y_hall_s = y_inner_n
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
        L = round(u_to - u_from, 3)
        if L < GRAMMAR_MIN_W:
            return 0
        # THE PROPORTION LAW is a floor on a cell's width as well as a
        # ceiling: a 3.7 m chamber in a 6.7 m strip is "too skinny"
        strip_d = abs(v1 - v0)
        pref_w = max(4.0, round(0.57 * strip_d, 2))

        placed_reqs: list[dict] = []
        wants: list[float] = []

        # 1. Take rooms from queue while they fit at preferred width
        while queue:
            req = queue[0]
            want = max(CHAMBER_PREF_W.get(req["kind"], 4.0), pref_w)
            if not placed_reqs:
                placed_reqs.append(queue.pop(0))
                wants.append(want)
            elif sum(wants) + want <= L:
                placed_reqs.append(queue.pop(0))
                wants.append(want)
            else:
                break

        # 2. Leftover length: if genuinely empty, fill with reserved guest chambers at 4.0 m;
        # if queue ran out and large leftover remains, add guest chambers; otherwise widen!
        if fill:
            rem_L = L - sum(wants)
            if not placed_reqs:
                # Genuinely empty strip: fill with reserved guest chambers
                n = _n_lodge(L, strip_d)
                for _ in range(max(1, n)):
                    placed_reqs.append(_filler_req())
                    wants.append(pref_w)
            elif rem_L >= pref_w:
                n_fill = int(rem_L // pref_w)
                for _ in range(n_fill):
                    placed_reqs.append(_filler_req())
                    wants.append(pref_w)

        if not placed_reqs:
            return 0

        spans = slice_run((u_from, u_to), wants, GRAMMAR_MIN_W)
        if spans is None:
            spans = slice_run((u_from, u_to), [GRAMMAR_MIN_W] * len(wants), GRAMMAR_MIN_W)

        if spans is None:
            return 0

        for i, (req, (u0, u1)) in enumerate(zip(placed_reqs, spans)):
            key = f"{prefix}{i}"
            r_name = _chamber_name(req, names, themes, theme_i)
            # Ensure name law words do not appear in generated chamber names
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

        return len(placed_reqs)

    # --- COURTS --------------------------------------------------------------
    courts: list[list[float]] = []

    # Outer Court (Courtyard)
    court_outer_rect = [x_w, y_outer_s, x_e, y_outer_n]
    d.room("courtyard", "Courtyard", 0, court_outer_rect, "courtyard", "none")
    courts.append(court_outer_rect)

    # Inner Court
    court_inner_rect = [x_w, y_inner_s, x_e, y_inner_n]
    d.room("inner_court", "Inner Court", 0, court_inner_rect, "inner_court", "none")
    courts.append(court_inner_rect)

    # Service Court (if kitchen court built)
    if has_kc:
        kc_x_east = round(x_w - d_west, 3)
        kc_x_court_e = round(kc_x_east - d_kc, 3)
        kc_x_court_w = round(kc_x_court_e - kc_w, 3)
        kc_x_west = round(kc_x_court_w - d_kc, 3)

        kc_y_court_n = y_inner_n
        kc_y_north = round(y_inner_n + d_kc, 3)
        kc_y_court_s = round(y_inner_n - kc_l, 3)
        kc_y_south = round(kc_y_court_s - d_kc, 3)

        kc_court_rect = [kc_x_court_w, kc_y_court_s, kc_x_court_e, kc_y_court_n]
        d.room("service_court", "Service Court", 0, kc_court_rect, "kitchen_court", "none")
        courts.append(kc_court_rect)

    # --- Z 0: CORNER STAIR TOWERS --------------------------------------------
    sw_sq = (round(x_w - d_west, 3), 0.0, x_w, d_gate)
    se_sq = (x_e, 0.0, round(x_e + d_east, 3), d_gate)
    nw_sq = (round(x_w - d_west, 3), y_inner_n, x_w, y_hall_n)
    ne_sq = (x_e, y_inner_n, round(x_e + d_east, 3), y_hall_n)

    if is_round:
        # the grammar's tower spread (2.6-4.4, peak 3.2), not 0.7-0.9 of the
        # gate range's depth: a drum of 8 m apothem bulged clear out of its
        # corner square and stood on the kitchen court's larder
        drum_ap = round(spread(rng.uniform(0.7, 0.9), 0.7, 0.9, TOWER_APOTHEM), 3)
        sw_poly, sw_rect, sw_bbox = corner_drum(sw_sq, "SW", drum_ap)
        se_poly, se_rect, se_bbox = corner_drum(se_sq, "SE", drum_ap)
        nw_poly, nw_rect, nw_bbox = corner_drum(nw_sq, "NW", drum_ap)
        ne_poly, ne_rect, ne_bbox = corner_drum(ne_sq, "NE", drum_ap)
    else:
        sw_rect, sw_bbox = sw_sq, sw_sq
        se_rect, se_bbox = se_sq, se_sq
        nw_rect, nw_bbox = nw_sq, nw_sq
        ne_rect, ne_bbox = ne_sq, ne_sq

    r_sw_0 = d.room("stair_sw_0", "Southwest Tower Stair", 0, sw_rect, "stairs", "none")
    r_se_0 = d.room("stair_se_0", "Southeast Tower Stair", 0, se_rect, "stairs", "none")
    r_nw_0 = d.room("stair_nw_0", "Northwest Tower Stair", 0, nw_rect, "stairs", "none")
    r_ne_0 = d.room("stair_ne_0", "Northeast Tower Stair", 0, ne_rect, "stairs", "none")
    if is_round:
        r_sw_0["poly"] = sw_poly
        r_se_0["poly"] = se_poly
        r_nw_0["poly"] = nw_poly
        r_ne_0["poly"] = ne_poly

    # --- Z 0: SOUTH GATE RANGE -----------------------------------------------
    gw2 = round(GATE_W / 2.0, 3)
    gate_rect = (round(x_mid - gw2, 3), 0.0, round(x_mid + gw2, 3), d_gate)
    d.room("gate_passage", "Gate Passage", 0, gate_rect, "gate_passage", "none")
    d.door("gate_passage", "courtyard")

    # West of gate passage: Porter's Lodge
    porter_rect = (x_w, 0.0, round(x_mid - gw2, 3), d_gate)
    d.room("porter_lodge", "Porter's Lodge", 0, porter_rect, "porter_lodge", "court")
    d.door("porter_lodge", "courtyard")
    d.door("gate_passage", "porter_lodge")
    d.door("porter_lodge", "stair_sw_0")

    # East of gate passage: Guard Room, Gaol, Barracks
    # Gaol floor is SMALL_MIN_W (2.8 m); guard room is SMALL_MIN_W (2.8 m); barracks is GRAMMAR_MIN_W (3.4 m)
    east_span = x_e - (x_mid + gw2)
    gaol_w = round(max(SMALL_MIN_W, min(3.4, east_span * 0.25)), 3)
    rem_gb = east_span - gaol_w
    gb_spans = slice_run((round(x_mid + gw2, 3), round(x_mid + gw2 + rem_gb, 3)), [4.0, 4.8], GRAMMAR_MIN_W)
    if gb_spans is None:
        gb_spans = slice_run((round(x_mid + gw2, 3), round(x_mid + gw2 + rem_gb, 3)), [GRAMMAR_MIN_W, GRAMMAR_MIN_W], GRAMMAR_MIN_W)
    guard_w = round(gb_spans[0][1] - gb_spans[0][0], 3)
    barracks_w = round(gb_spans[1][1] - gb_spans[1][0], 3)

    x_g0 = round(x_mid + gw2, 3)
    x_g1 = round(x_g0 + guard_w, 3)
    x_g2 = round(x_g1 + gaol_w, 3)
    x_g3 = x_e

    # Guard room
    d.room("guard_room", "Guard Room", 0, (x_g0, 0.0, x_g1, d_gate),
           "guard_room", "court", beds=[("Bunk Bed", min(bunks, 4))],
           owners=garrison[:8], privacy=1)
    d.door("gate_passage", "guard_room")
    d.door("guard_room", "courtyard")

    # Gaol (locked gate door dc 15 off guard room)
    d.room("gaol", "Gaol", 0, (x_g1, 0.0, x_g2, d_gate), "gaol", "none", privacy=2)
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    # Barracks
    d.room("barracks", "Garrison Barracks", 0, (x_g2, 0.0, x_g3, d_gate),
           "barracks", "court", beds=[("Bunk Bed", max(0, bunks - 4))],
           owners=garrison[8:], privacy=1)
    d.door("barracks", "courtyard")
    d.door("barracks", "stair_se_0")

    # --- Z 0: OUTER COURT SIDE RANGES ----------------------------------------
    # West outer range: Stables / Smithy / Lodging cells
    side_w_outer = _Side("W_out", False, x_w - d_west, 1.0, d_west, y_outer_s, y_outer_n)
    w_out_cur = y_outer_s

    # Stables
    if opt["stables"] and (y_outer_n - w_out_cur >= 6.0 + GRAMMAR_MIN_W):
        stables_l = min(7.5, (y_outer_n - w_out_cur) - 6.0)
        d.room("stables", "Stables", 0, side_w_outer.rect(w_out_cur, w_out_cur + stables_l, 0.0, d_west),
               "stables", "court")
        d.door("stables", "courtyard")
        w_out_cur += stables_l

    # Smithy
    if opt["smithy"] and (y_outer_n - w_out_cur >= 4.0 + GRAMMAR_MIN_W):
        smithy_l = min(5.0, (y_outer_n - w_out_cur) - 4.0)
        d.room("smithy", "Smithy", 0, side_w_outer.rect(w_out_cur, w_out_cur + smithy_l, 0.0, d_west),
               "smithy", "court")
        d.door("smithy", "courtyard")
        w_out_cur += smithy_l

    # Lodging cells in the rest of west outer range
    w_cells_span = (w_out_cur, y_outer_n)
    span_w = y_outer_n - w_out_cur
    if span_w >= GRAMMAR_MIN_W:
        n_w_cells = _n_lodge(span_w, d_west)
        w_spans = (slice_run(w_cells_span, [span_w / n_w_cells] * n_w_cells, GRAMMAR_MIN_W)
                   if n_w_cells else None)
        if w_spans:
            for i, (u0, u1) in enumerate(w_spans):
                k = f"outer_w_cell_{i}"
                d.room(k, f"Garrison Quarters {i + 1}" if i == 0 else f"Outer Lodging {i}", 0,
                       side_w_outer.rect(u0, u1, 0.0, d_west), "lodging", "court")
                d.door(k, "courtyard")

    # East outer range: Wardrobe, Counting House, Lodging cells
    side_e_outer = _Side("E_out", False, x_e + d_east, -1.0, d_east, y_outer_s, y_outer_n)
    e_out_cur = y_outer_s

    # Wardrobe
    if y_outer_n - e_out_cur >= 4.5 + GRAMMAR_MIN_W:
        wardrobe_l = 4.5
        d.room("wardrobe", "Wardrobe", 0, side_e_outer.rect(e_out_cur, e_out_cur + wardrobe_l, 0.0, d_east),
               "wardrobe", "court")
        d.door("wardrobe", "courtyard")
        e_out_cur += wardrobe_l

    # Counting House
    if y_outer_n - e_out_cur >= 4.5 + GRAMMAR_MIN_W:
        counting_l = 4.5
        d.room("counting", "Counting House", 0, side_e_outer.rect(e_out_cur, e_out_cur + counting_l, 0.0, d_east),
               "counting", "court")
        d.door("counting", "courtyard")
        e_out_cur += counting_l

    # Lodgings in remainder of east outer range
    e_cells_span = (e_out_cur, y_outer_n)
    span_e = y_outer_n - e_out_cur
    if span_e >= GRAMMAR_MIN_W:
        n_e_cells = _n_lodge(span_e, d_east)
        e_spans = (slice_run(e_cells_span, [span_e / n_e_cells] * n_e_cells, GRAMMAR_MIN_W)
                   if n_e_cells else None)
        if e_spans:
            for i, (u0, u1) in enumerate(e_spans):
                k = f"outer_e_cell_{i}"
                d.room(k, f"Outer Guest Room {i + 1}", 0,
                       side_e_outer.rect(u0, u1, 0.0, d_east), "lodging", "court")
                d.door(k, "courtyard")

    # --- Z 0: CROSS-RANGE ----------------------------------------------------
    inner_gate_rect = (round(x_mid - gw2, 3), y_cross_s, round(x_mid + gw2, 3), y_cross_n)
    d.room("inner_gate", "Inner Gate", 0, inner_gate_rect, "mural_passage", "none")
    d.door("inner_gate", "courtyard")
    d.door("inner_gate", "inner_court")

    chapel_rect = (x_w, y_cross_s, round(x_mid - gw2, 3), y_cross_n)
    d.room("chapel", "Chapel", 0, chapel_rect, "chapel", "court", fancy=1)
    d.door("chapel", "inner_gate")
    d.door("chapel", "inner_court")

    armoury_rect = (round(x_mid + gw2, 3), y_cross_s, x_e, y_cross_n)
    d.room("armoury", "Armoury", 0, armoury_rect, "armoury", "court")
    d.door("armoury", "inner_gate")
    d.door("armoury", "inner_court")

    vestry_rect = (round(x_w - d_west, 3), y_cross_s, x_w, y_cross_n)
    d.room("vestry", "Vestry", 0, vestry_rect, "oratory", "outer")
    d.door("chapel", "vestry")

    guard_annex_rect = (x_e, y_cross_s, round(x_e + d_east, 3), y_cross_n)
    d.room("guard_annex", "Armourer's Store", 0, guard_annex_rect, "lodging", "outer")
    d.door("armoury", "guard_annex")

    # --- Z 0: INNER COURT SIDE RANGES & KITCHEN ------------------------------
    side_w_inner = _Side("W_in", False, x_w - d_west, 1.0, d_west, y_inner_s, y_inner_n)
    side_e_inner = _Side("E_in", False, x_e + d_east, -1.0, d_east, y_inner_s, y_inner_n)

    servery_rect = (round(x_w - d_west, 3), round(y_inner_n - servery_l, 3), x_w, y_inner_n)
    d.room("servery", "Servery", 0, servery_rect, "servery", "court")
    d.door("servery", "inner_court")
    d.door("servery", "stair_nw_0")

    if not has_kc:
        # Kitchen suite placed in West Inner range
        # Sliced so kitchen is at the north end, directly abutting servery!
        w_svc_span = (y_inner_s, round(y_inner_n - servery_l, 3))
        available = w_svc_span[1] - w_svc_span[0]
        svc_wants = [
            ("larder", "Larder", "larder", 3.2),
            ("pantry", "Pantry", "pantry", 3.2),
            ("buttery", "Buttery", "buttery", 3.2),
            ("kitchen", "Kitchen", "kitchen", 5.5),
        ]
        rem = available - sum(w[3] for w in svc_wants)
        if opt["servants_hall"] and rem >= 4.5:
            svc_wants.insert(0, ("servants_hall", "Servants' Hall", "servants_hall", 4.5))
            rem -= 4.5
        if opt["still_room"] and rem >= 3.0:
            svc_wants.insert(0, ("still_room", "Still Room", "still_room", 3.0))
            rem -= 3.0
        if opt["dairy"] and rem >= 3.0:
            svc_wants.insert(0, ("dairy", "Dairy", "dairy", 3.0))
            rem -= 3.0

        spans = slice_run(w_svc_span, [w[3] for w in svc_wants], SMALL_MIN_W)
        if spans is None:
            svc_wants = [
                ("larder", "Larder", "larder", 3.0),
                ("pantry", "Pantry", "pantry", 3.0),
                ("buttery", "Buttery", "buttery", 3.0),
                ("kitchen", "Kitchen", "kitchen", 4.5),
            ]
            spans = slice_run(w_svc_span, [w[3] for w in svc_wants], SMALL_MIN_W)

        for (k, nm, kind, _), (u0, u1) in zip(svc_wants, spans):
            d.room(k, nm, 0, side_w_inner.rect(u0, u1, 0.0, d_west), kind, "court")
            d.door(k, "inner_court")
        d.door("kitchen", "servery")
    else:
        # THE BUTTERY AND THE PANTRY BELONG BY THE SCREENS. Out in the
        # kitchen court they were five doors from the great hall and the
        # kitchen law allows three: they now take the two bays of the west
        # inner range immediately below the servery, which is itself beside
        # the hall's own stair tower.
        y_serv_s = round(y_inner_n - servery_l, 3)
        bp_l = 3.4
        y_but_s = round(y_serv_s - bp_l, 3)
        y_pan_s = round(y_but_s - bp_l, 3)
        d.room("buttery", "Buttery", 0, side_w_inner.rect(y_but_s, y_serv_s, 0.0, d_west),
               "buttery", "court")
        d.door("buttery", "servery")
        d.door("buttery", "inner_court")
        d.room("pantry", "Pantry", 0, side_w_inner.rect(y_pan_s, y_but_s, 0.0, d_west),
               "pantry", "court")
        d.door("pantry", "buttery")
        d.door("pantry", "inner_court")

        # Lodgings in West Inner range (below the buttery and pantry)
        span_w_in = y_pan_s - y_inner_s
        n_w_in = _n_lodge(span_w_in, d_west)
        w_in_spans = (slice_run((y_inner_s, y_pan_s), [span_w_in / n_w_in] * n_w_in,
                                GRAMMAR_MIN_W) if n_w_in else None)
        if w_in_spans:
            for i, (u0, u1) in enumerate(w_in_spans):
                k = f"inner_w_lodge_{i}"
                d.room(k, f"Inner Lodging {i + 1}", 0,
                       side_w_inner.rect(u0, u1, 0.0, d_west), "lodging", "court")
                d.door(k, "inner_court")

        # Kitchen Court rooms around Service Court
        # East range of KC: Kitchen directly abuts servery through x = x_w - d_west
        d.room("kitchen", "Kitchen", 0,
               (kc_x_court_e, round(y_inner_n - servery_l, 3), kc_x_east, y_inner_n),
               "kitchen", "court")
        d.door("kitchen", "servery")
        d.door("kitchen", "service_court")

        # East range of KC, south of the kitchen: the laundry (the buttery
        # that used to stand here has gone to the screens)
        d.room("laundry", "Laundry", 0,
               (kc_x_court_e, kc_y_court_s, kc_x_east, round(y_inner_n - servery_l, 3)),
               "laundry", "court")
        d.door("laundry", "service_court")

        # North range of KC: the larder, its whole width -- stopping short of
        # the north-west drum, which bulges WEST of the west range's own face
        # and stood on the larder's east end
        lar_e = min(kc_x_east, round(nw_bbox[0], 3)) if is_round else kc_x_east
        if lar_e - kc_x_west < SMALL_MIN_W:
            lar_e = kc_x_east
        d.room("larder", "Larder", 0, (kc_x_west, kc_y_court_n, lar_e, kc_y_north),
               "larder", "court")
        d.door("larder", "service_court")

        # West range of KC: Still Room & Dairy
        kc_w_mid = round((kc_y_court_s + kc_y_court_n) / 2.0, 3)
        d.room("still_room", "Still Room", 0, (kc_x_west, kc_y_court_s, kc_x_court_w, kc_w_mid),
               "still_room", "court")
        d.door("still_room", "service_court")

        d.room("dairy", "Dairy", 0, (kc_x_west, kc_w_mid, kc_x_court_w, kc_y_court_n),
               "dairy", "court")
        d.door("dairy", "service_court")

        # South range of KC: Bakehouse, Brewhouse, Servants' Hall
        sb_spans = slice_run((kc_x_west, kc_x_east), [5.5, 5.5, 6.0], SMALL_MIN_W)
        d.room("bakehouse", "Bakehouse", 0, (sb_spans[0][0], kc_y_south, sb_spans[0][1], kc_y_court_s),
               "bakehouse", "court")
        d.door("bakehouse", "service_court")

        d.room("brewhouse", "Brewhouse", 0, (sb_spans[1][0], kc_y_south, sb_spans[1][1], kc_y_court_s),
               "brewhouse", "court")
        d.door("brewhouse", "service_court")

        d.room("servants_hall", "Servants' Hall", 0, (sb_spans[2][0], kc_y_south, sb_spans[2][1], kc_y_court_s),
               "servants_hall", "court")
        d.door("servants_hall", "service_court")

    # East Inner Range: Officer chambers & lodgings
    e_in_span = (y_inner_s, y_inner_n)
    span_e_in = y_inner_n - y_inner_s
    n_e_in = _n_lodge(span_e_in, d_east)
    e_in_spans = (slice_run(e_in_span, [span_e_in / n_e_in] * n_e_in, GRAMMAR_MIN_W)
                  if n_e_in else None)
    if e_in_spans:
        for i, (u0, u1) in enumerate(e_in_spans):
            k = f"inner_e_lodge_{i}"
            d.room(k, f"Steward's Lodging" if i == 0 else f"Officer Lodging {i}", 0,
                   side_e_inner.rect(u0, u1, 0.0, d_east), "lodging", "court")
            d.door(k, "inner_court")

    # --- Z 0: HALL RANGE -----------------------------------------------------
    screens_rect = (x_w, y_inner_n, round(x_w + SCREENS_W, 3), y_hall_n)
    d.room("screens", "Screens Passage", 0, screens_rect, "mural_passage", "none")
    d.door("screens", "inner_court")
    d.door("screens", "stair_nw_0")

    hall_rect = (round(x_w + SCREENS_W, 3), y_inner_n, x_e, y_hall_n)
    d.room("great_hall", "Great Hall", 0, hall_rect, "great_hall", "court", fancy=2)
    d.door("great_hall", "screens")
    d.door("great_hall", "inner_court")
    d.door("great_hall", "stair_ne_0")

    # --- Z -1: UNDERCROFT & WINE CELLAR --------------------------------------
    r_nw_m1 = d.room("stair_nw_-1", "Northwest Tower Stair", -1, nw_rect, "stairs", "none")
    if is_round:
        r_nw_m1["poly"] = nw_poly
    d.stairs.append(["stair_nw_-1", "stair_nw_0"])

    wine_w = 6.0
    undercroft_rect = (x_w, y_inner_n, round(x_e - wine_w, 3), y_hall_n)
    d.room("undercroft", "Undercroft", -1, undercroft_rect, "undercroft", "none")
    d.door("stair_nw_-1", "undercroft")

    # the wine cellar and a store share the bay at the undercroft's end
    x_store = round(x_e - wine_w / 2.0, 3)
    wine_rect = (round(x_e - wine_w, 3), y_inner_n, x_store, y_hall_n)
    d.room("wine_cellar", "Wine Cellar", -1, wine_rect, "wine_cellar", "none")
    d.door("undercroft", "wine_cellar", locked=True, dc=14, kind="gate")

    d.room("cellar_store", "The Cellar Store", -1, (x_store, y_inner_n, x_e, y_hall_n),
           "undercroft", "none")
    d.door("wine_cellar", "cellar_store")

    # --- Z 1: UPPER FLOOR ----------------------------------------------------
    r_sw_1 = d.room("stair_sw_1", "Southwest Tower Stair", 1, sw_rect, "stairs", "none")
    r_se_1 = d.room("stair_se_1", "Southeast Tower Stair", 1, se_rect, "stairs", "none")
    r_nw_1 = d.room("stair_nw_1", "Northwest Tower Stair", 1, nw_rect, "stairs", "none")
    r_ne_1 = d.room("stair_ne_1", "Northeast Tower Stair", 1, ne_rect, "stairs", "none")
    if is_round:
        r_sw_1["poly"] = sw_poly
        r_se_1["poly"] = se_poly
        r_nw_1["poly"] = nw_poly
        r_ne_1["poly"] = ne_poly
    d.stairs.append(["stair_sw_0", "stair_sw_1"])
    d.stairs.append(["stair_se_0", "stair_se_1"])
    d.stairs.append(["stair_nw_0", "stair_nw_1"])
    d.stairs.append(["stair_ne_0", "stair_ne_1"])

    # 1. Outer Court Galleries on z 1
    g_out_s_rect = (x_w, round(d_gate - GALLERY_DEPTH, 3), x_e, d_gate)
    d.room("gal_outer_s1", "Outer South Gallery", 1, g_out_s_rect, "mural_passage", "court")
    if not is_round:
        d.door("gal_outer_s1", "stair_sw_1")
        d.door("gal_outer_s1", "stair_se_1")
    deal_chambers(1, _Side("S_gate", True, 0.0, 1.0, d_gate, x_w, x_e),
                  x_w, x_e, 0.0, d_gate - GALLERY_DEPTH, "gate1_", queue_all, "gal_outer_s1")

    g_out_w_rect = (round(x_w - GALLERY_DEPTH, 3), y_outer_s, x_w, y_outer_n)
    d.room("gal_outer_w1", "Outer West Gallery", 1, g_out_w_rect, "mural_passage", "court")
    if not is_round:
        d.door("gal_outer_w1", "stair_sw_1")
    deal_chambers(1, side_w_outer, y_outer_s, y_outer_n, 0.0, d_west - GALLERY_DEPTH,
                  "w_out1_", queue_all, "gal_outer_w1")

    g_out_e_rect = (x_e, y_outer_s, round(x_e + GALLERY_DEPTH, 3), y_outer_n)
    d.room("gal_outer_e1", "Outer East Gallery", 1, g_out_e_rect, "mural_passage", "court")
    if not is_round:
        d.door("gal_outer_e1", "stair_se_1")
    deal_chambers(1, side_e_outer, y_outer_s, y_outer_n, 0.0, d_east - GALLERY_DEPTH,
                  "e_out1_", queue_all, "gal_outer_e1")

    # 2. Mid Gallery Links alongside Cross-Range
    g_mid_w_rect = (round(x_w - GALLERY_DEPTH, 3), y_cross_s, x_w, y_cross_n)
    d.room("gal_west_mid1", "West Gallery Link", 1, g_mid_w_rect, "mural_passage", "none")
    d.door("gal_west_mid1", "gal_outer_w1")

    g_mid_e_rect = (x_e, y_cross_s, round(x_e + GALLERY_DEPTH, 3), y_cross_n)
    d.room("gal_east_mid1", "East Gallery Link", 1, g_mid_e_rect, "mural_passage", "none")
    d.door("gal_east_mid1", "gal_outer_e1")

    # 3. Cross-Range on z 1: Council Hall & War Room
    council_rect = (x_w, y_cross_s, x_mid, y_cross_n)
    d.room("council", "The Council Hall", 1, council_rect, "council", "outer", fancy=2)
    d.door("council", "gal_west_mid1")

    war_room_rect = (x_mid, y_cross_s, x_e, y_cross_n)
    d.room("war_room", "War Room", 1, war_room_rect, "war_room", "outer", fancy=1)
    d.door("war_room", "gal_east_mid1")
    d.door("council", "war_room")

    # 4. Inner Court Galleries & Side Ranges on z 1
    # Long Gallery along court side of one side range; 2.2 m gallery on the other
    if lg_side == "E":
        w_gal_key = "gal_inner_w1"
        e_gal_key = "long_gallery"

        # East gets Long Gallery (4.0 m deep)
        lg_rect = (x_e, y_cross_n, round(x_e + LONG_GALLERY_DEPTH, 3), y_inner_n)
        d.room("long_gallery", "Long Gallery", 1, lg_rect, "long_gallery", "court", fancy=2)
        if not is_round:
            d.door("long_gallery", "stair_ne_1")
        d.door("long_gallery", "gal_east_mid1")
        deal_chambers(1, side_e_inner, y_cross_n, y_inner_n, 0.0, d_east - LONG_GALLERY_DEPTH,
                      "in_e1_", queue_all, "long_gallery")

        # West gets standard 2.2 m gallery
        g_in_w_rect = (round(x_w - GALLERY_DEPTH, 3), y_cross_n, x_w, y_inner_n)
        d.room("gal_inner_w1", "Inner West Gallery", 1, g_in_w_rect, "mural_passage", "court")
        if not is_round:
            d.door("gal_inner_w1", "stair_nw_1")
        d.door("gal_inner_w1", "gal_west_mid1")
    else:
        w_gal_key = "long_gallery"
        e_gal_key = "gal_inner_e1"

        # West gets Long Gallery (4.0 m deep)
        lg_rect = (round(x_w - LONG_GALLERY_DEPTH, 3), y_cross_n, x_w, y_inner_n)
        d.room("long_gallery", "Long Gallery", 1, lg_rect, "long_gallery", "court", fancy=2)
        if not is_round:
            d.door("long_gallery", "stair_nw_1")
        d.door("long_gallery", "gal_west_mid1")

        # East gets standard 2.2 m gallery
        g_in_e_rect = (x_e, y_cross_n, round(x_e + GALLERY_DEPTH, 3), y_inner_n)
        d.room("gal_inner_e1", "Inner East Gallery", 1, g_in_e_rect, "mural_passage", "court")
        if not is_round:
            d.door("gal_inner_e1", "stair_ne_1")
        d.door("gal_inner_e1", "gal_east_mid1")
        deal_chambers(1, side_e_inner, y_cross_n, y_inner_n, 0.0, d_east - GALLERY_DEPTH,
                      "in_e1_", queue_all, "gal_inner_e1")

    # Deal chambers on West Inner range
    w_chamber_depth = d_west - (LONG_GALLERY_DEPTH if lg_side == "W" else GALLERY_DEPTH)
    if has_kc:
        deal_chambers(1, side_w_inner, y_inner_s, y_inner_n, 0.0, w_chamber_depth,
                      "in_w1_", queue_all, w_gal_key)
    else:
        # If no KC, servant dorms sit at the north end of West Inner range
        pref_w = CHAMBER_PREF_W["servant_dorm"]
        min_w = GRAMMAR_MIN_W
        wants = [pref_w] * len(dorms)
        total_w = sum(wants)
        avail = y_inner_n - y_inner_s
        strip_len = min(avail, max(servery_l, total_w))
        spans = slice_run((round(y_inner_n - strip_len, 3), y_inner_n), wants, min_w)
        if spans is None:
            spans = slice_run((round(y_inner_n - strip_len, 3), y_inner_n), [min_w] * len(dorms), min_w)
        if spans:
            for i, (req, (u0, u1)) in enumerate(zip(dorms, spans)):
                dorm_rect = side_w_inner.rect(u0, u1, 0.0, w_chamber_depth)
                k = f"servant_dorm_{i + 1}"
                nm = _chamber_name(req, names, themes, theme_i) or req.get("label") or "Servants' Dormitory"
                for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
                    if word.lower() in nm.lower():
                        nm = nm.replace(word, "Chamber")
                d.room(k, nm, 1, dorm_rect, "servant_dorm", "outer",
                       beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                       reserved=(not req["owners"]), privacy=1)
                d.door(w_gal_key, k)
            dorm_y0 = spans[0][0]
        else:
            dorm_y0 = y_inner_n
        # Deal chambers up to dorm_y0 so there is zero overlap with servant dorms!
        deal_chambers(1, side_w_inner, y_inner_s, dorm_y0, 0.0, w_chamber_depth,
                      "in_w1_", queue_all, w_gal_key)

    # 5. Hall Range on z 1: North Gallery, Solar, Garderobe, Withdrawing Chamber
    g_north_rect = (x_w, y_inner_n, x_e, round(y_inner_n + GALLERY_DEPTH, 3))
    d.room("gal_north1", "North Gallery", 1, g_north_rect, "mural_passage", "court")
    if not is_round:
        d.door("gal_north1", "stair_nw_1")
        d.door("gal_north1", "stair_ne_1")

    # High end of hall range (East): Solar + Garderobe + Withdrawing Chamber
    solar_w = 6.4
    garderobe_w = 1.9
    withdrawing_w = 4.0 if opt["withdrawing_chamber"] else 0.0

    cur_hall_e = x_e
    solar_rect = (round(cur_hall_e - solar_w, 3), round(y_inner_n + GALLERY_DEPTH, 3), cur_hall_e, y_hall_n)
    cur_hall_e = round(cur_hall_e - solar_w, 3)

    solar_title = f"{lord_name}'s Solar" if lord_name else "Solar"
    lord_beds = [tuple(b) for b in lord_req["beds"]] if lord_req else [("Lord's Bed", 1)]
    lord_owners = list(lord_req["owners"]) if lord_req else []
    lord_cradles = lord_req.get("cradles", 0) if lord_req else 0

    d.room("solar", solar_title, 1, solar_rect, "family_chamber", "outer",
           beds=lord_beds, owners=lord_owners, cradles=lord_cradles,
           privacy=3, fancy=2)
    d.door("gal_north1", "solar")

    gard_rect = (round(cur_hall_e - garderobe_w, 3), round(y_inner_n + GALLERY_DEPTH, 3), cur_hall_e, y_hall_n)
    d.room("garderobe_solar", "Garderobe", 1, gard_rect, "garderobe", "none", privacy=3)
    d.door("solar", "garderobe_solar")
    d.door("gal_north1", "garderobe_solar")
    cur_hall_e = round(cur_hall_e - garderobe_w, 3)

    if withdrawing_w > 0.0:
        withdr_rect = (round(cur_hall_e - withdrawing_w, 3), round(y_inner_n + GALLERY_DEPTH, 3), cur_hall_e, y_hall_n)
        d.room("withdrawing", "The Withdrawing Chamber", 1, withdr_rect,
               "withdrawing_chamber", "outer", fancy=1)
        d.door("gal_north1", "withdrawing")
        cur_hall_e = round(cur_hall_e - withdrawing_w, 3)

    # Remainder of hall range on z 1: family chambers / lodgings
    deal_chambers(1, _Side("N_hall", True, y_hall_n, -1.0, d_hall, x_w, cur_hall_e),
                  x_w, cur_hall_e, 0.0, d_hall - GALLERY_DEPTH, "hall1_", queue_all, "gal_north1")

    # 6. Servant Dormitories on z 1 when KC is built
    if has_kc:
        req0 = dorms[0]
        nm0 = _chamber_name(req0, names, themes, theme_i) or req0.get("label") or "Servants' Dormitory"
        for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
            if word.lower() in nm0.lower():
                nm0 = nm0.replace(word, "Chamber")
        dorm_rect = (kc_x_court_e, round(y_inner_n - servery_l, 3), kc_x_east, kc_y_north)
        d.room("servant_dorm_1", nm0, 1, dorm_rect, "servant_dorm", "outer",
               beds=[tuple(b) for b in req0["beds"]], owners=req0["owners"],
               reserved=(not req0["owners"]), privacy=1)
        if not is_round:
            d.door("stair_nw_1", "servant_dorm_1")

        # Additional dorm space over north range of KC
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
                    nm = _chamber_name(req, names, themes, theme_i) or req.get("label") or "Maids' Quarters"
                    for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
                        if word.lower() in nm.lower():
                            nm = nm.replace(word, "Chamber")
                    d.room(k, nm, 1, (u0, kc_y_court_n, u1, kc_y_north),
                           "servant_dorm", "outer", beds=[tuple(b) for b in req["beds"]],
                           owners=req["owners"], reserved=(not req["owners"]), privacy=1)
                    d.door(prev_k, k)
                    prev_k = k

    if is_round:
        existing_doors = {(door["a"], door["b"]) for door in d.doors} | {(door["b"], door["a"]) for door in d.doors}
        for st_key in ("stair_sw_1", "stair_se_1", "stair_nw_1", "stair_ne_1"):
            st_room = d.by_key[st_key]
            for other in d.rooms:
                if other["z"] == 1 and other["key"] != st_key and not other["key"].startswith("stair_"):
                    if (st_key, other["key"]) not in existing_doors:
                        if shared_segment_point(st_room, other, min_span=0.9):
                            d.door(st_key, other["key"])
                            existing_doors.add((st_key, other["key"]))
                            existing_doors.add((other["key"], st_key))

    # --- STOREY 2 (z = 2): BATTLEMENTS OR CHAMBER FLOOR ----------------------
    waives = []
    if s_pref == 2:
        # At s_pref 2: South Walk over gate range at z 2 from SE stair tower
        r_se_2 = d.room("stair_se_2", "Southeast Tower Stair", 2, se_rect, "stairs", "none")
        if is_round:
            r_se_2["poly"] = se_poly
        d.stairs.append(["stair_se_1", "stair_se_2"])
        walk_rect = (x_w, 0.0, x_e, d_gate if is_round else 2.6)
        d.room("south_walk", "South Walk", 2, walk_rect, "battlements", "none")
        d.door("south_walk", "stair_se_2")
    else:
        # At s_pref 3: Waive battlements with reason
        # "battlements waived at s_pref 3: three-storey ranges form the defensive curtain without a separate wall-walk"
        waives.append("battlements")

        # Upper chamber floors on z 2
        r_sw_2 = d.room("stair_sw_2", "Southwest Tower Stair", 2, sw_rect, "stairs", "none")
        r_se_2 = d.room("stair_se_2", "Southeast Tower Stair", 2, se_rect, "stairs", "none")
        r_nw_2 = d.room("stair_nw_2", "Northwest Tower Stair", 2, nw_rect, "stairs", "none")
        r_ne_2 = d.room("stair_ne_2", "Northeast Tower Stair", 2, ne_rect, "stairs", "none")
        if is_round:
            r_sw_2["poly"] = sw_poly
            r_se_2["poly"] = se_poly
            r_nw_2["poly"] = nw_poly
            r_ne_2["poly"] = ne_poly
        d.stairs.append(["stair_sw_1", "stair_sw_2"])
        d.stairs.append(["stair_se_1", "stair_se_2"])
        d.stairs.append(["stair_nw_1", "stair_nw_2"])
        d.stairs.append(["stair_ne_1", "stair_ne_2"])

        # z 2 galleries along outer ranges
        d.room("gal_outer_w2", "Upper West Gallery", 2, g_out_w_rect, "mural_passage", "court")
        if not is_round:
            d.door("gal_outer_w2", "stair_sw_2")
        deal_chambers(2, side_w_outer, y_outer_s, y_outer_n, 0.0, d_west - GALLERY_DEPTH,
                      "w_out2_", queue_all, "gal_outer_w2")

        d.room("gal_outer_e2", "Upper East Gallery", 2, g_out_e_rect, "mural_passage", "court")
        if not is_round:
            d.door("gal_outer_e2", "stair_se_2")
        deal_chambers(2, side_e_outer, y_outer_s, y_outer_n, 0.0, d_east - GALLERY_DEPTH,
                      "e_out2_", queue_all, "gal_outer_e2")

        if is_round:
            existing_doors_2 = {(door["a"], door["b"]) for door in d.doors} | {(door["b"], door["a"]) for door in d.doors}
            for st_key in ("stair_sw_2", "stair_se_2", "stair_nw_2", "stair_ne_2"):
                st_room = d.by_key[st_key]
                for other in d.rooms:
                    if other["z"] == 2 and other["key"] != st_key and not other["key"].startswith("stair_"):
                        if (st_key, other["key"]) not in existing_doors_2:
                            if shared_segment_point(st_room, other, min_span=0.9):
                                d.door(st_key, other["key"])
                                existing_doors_2.add((st_key, other["key"]))
                                existing_doors_2.add((other["key"], st_key))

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
    range_h = 4.4 + 3.4 * storeys
    tower_h = range_h + 3.2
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

    # Ranges
    # Gate range (split around gate passage box)
    box("range", (x_w, 0.0, round(x_mid - gw2, 3), d_gate), range_h, "gable")
    box("range", (round(x_mid + gw2, 3), 0.0, x_e, d_gate), range_h, "gable")
    # Outer side ranges
    box("range", (round(x_w - d_west, 3), y_outer_s, x_w, y_outer_n), range_h, "gable")
    box("range", (x_e, y_outer_s, round(x_e + d_east, 3), y_outer_n), range_h, "gable")
    # Mid side ranges (flanking cross range)
    box("range", (round(x_w - d_west, 3), y_cross_s, x_w, y_cross_n), range_h, "gable")
    box("range", (x_e, y_cross_s, round(x_e + d_east, 3), y_cross_n), range_h, "gable")
    # Cross range (split around inner gate)
    box("range", (x_w, y_cross_s, round(x_mid - gw2, 3), y_cross_n), range_h, "gable")
    box("range", (round(x_mid + gw2, 3), y_cross_s, x_e, y_cross_n), range_h, "gable")
    # Inner side ranges
    box("range", (round(x_w - d_west, 3), y_inner_s, x_w, y_inner_n), range_h, "gable")
    box("range", (x_e, y_inner_s, round(x_e + d_east, 3), y_inner_n), range_h, "gable")
    # Hall range
    box("range", (x_w, y_inner_n, x_e, y_hall_n), range_h, "gable")

    # Corner Towers
    t_shape = "cyl" if style["tower_shape"] == "round" else "box"
    if is_round:
        box("tower", sw_bbox, tower_h, "merlons", t_shape)
        box("tower", se_bbox, tower_h, "merlons", t_shape)
        box("tower", nw_bbox, tower_h, "merlons", t_shape)
        box("tower", ne_bbox, tower_h, "merlons", t_shape)
    else:
        box("tower", sw_rect, tower_h, "merlons", t_shape)
        box("tower", se_rect, tower_h, "merlons", t_shape)
        box("tower", nw_rect, tower_h, "merlons", t_shape)
        box("tower", ne_rect, tower_h, "merlons", t_shape)

    # Gates
    box("gate", gate_rect, range_h + 2.0, "merlons")
    box("gate", inner_gate_rect, range_h + 1.2, "merlons")

    # Kitchen court massing (if built)
    if has_kc:
        kc_h = 4.6 + 3.4
        box("range", (kc_x_west, kc_y_court_n, round(x_w - d_west, 3), kc_y_north), kc_h, "gable")
        box("range", (kc_x_west, kc_y_south, round(x_w - d_west, 3), kc_y_court_s), kc_h, "gable")
        box("range", (kc_x_west, kc_y_court_s, kc_x_court_w, kc_y_court_n), kc_h, "gable")
        box("range", (kc_x_court_e, kc_y_court_s, round(x_w - d_west, 3), kc_y_court_n), kc_h, "gable")

    # Calculate overall width and length for plan dict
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
        "archetype": "double_court",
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
        "_log": kc_log,
    }
