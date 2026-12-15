"""Archetype H — the palace-house (tiers 4-5; the country-house plan).

A grand symmetrical country-house / palace-house:
- A CENTRAL RANGE east-west (11.5 m deep, 52-55 m long grown to seat enfilade)
  * z0 in enfilade along south front:
    - Great Hall (key "great_hall", >= 200 m^2 at tier 4, >= 240 m^2 at tier 5, name "Great Hall")
    - Screens passage (key "screens", mural_passage) between hall and great stair
    - Grand Vestibule (kind antechamber) on south front in front of Great Stair
    - Great Stair (stacked 5.0 x 4.0, keys stairs_great_z) at the centre
    - East Hall Passage (kind mural_passage) connecting vestibule eastwards
    - Great Parlour (kind parlour, name "Great Parlour")
    - Withdrawing Chamber (kind withdrawing_chamber, name "Withdrawing Chamber")
    - Library (kind library, name "Library"), rear door to Pleasance, flush east door to Tower Lobby
  * z1 above:
    - Long Gallery (kind long_gallery, name "Long Gallery", 4.5 m deep, <= 40 m) on south front
    - Stair landing behind Long Gallery, doored to Long Gallery and stairs_great_1
    - Council Hall (key "council", name "The Council Hall") and War Room ("War Room") over hall end
    - State suite behind Long Gallery in enfilade (7.0 m deep):
      Great Chamber ("Great Chamber", kind great_chamber),
      Ante-Chamber ("Ante-Chamber", kind antechamber),
      Presence Chamber ("Presence Chamber", kind state_chamber),
      Audience Chamber ("Audience Chamber", kind state_chamber),
      Study ("Study", kind study)
  * BASEMENT z-1 under central range:
    - Undercroft (kind undercroft, name "Undercroft")
    - Wine Cellar (kind wine_cellar, name "Wine Cellar")
    - Treasury (kind treasury, name "Treasury", locked gate dc 18)
    - Reached by service stair and great stair

- HINGE TOWER (GREAT TOWER) at junction of central range and family wing:
  * Octagonal tower (geometry.hinge_tower, 8 sides, apothem = wing_depth / (2 * tan(22.5 deg)) = 8.45 m)
  * Face 180 is flush with the central block's east end wall (7.0 m wide)
  * z0: Tower Lobby (kind antechamber)
  * z1: The Solar (key "solar", kind family_chamber, f"{lord_name}'s Solar" or "Solar")
        with private Garderobe (kind garderobe) attached as a rect room to Face 0 (east)
  * z2: Great Chamber (kind great_chamber) when storeys == 3
  * Stacked Tower Stairs (kind stairs, 4.0 x 4.0 m) attached flush to Face 90 (north)
  * Doors: central block end <-> tower face 180, tower face <-> wing first room, tower <-> stair room

- FAMILY WING leaving the Hinge Tower at 45 degrees off the block's axis (rolled: +45 or -45):
  * End wall flush with the tower's face at 45 or 315 degrees
  * Rooms placed via strips.Strip(origin=face midpoint, axis=(cos a, sin a), depth=7.0)
  * Wing's court side (v in [-3.5, -1.3]) faces the forecourt and carries the passage
  * Chambers (v in [-1.3, 3.5]) off passage on each storey
  * Wardrobe (kind wardrobe) on z1 off Solar
  * Nursery (kind nursery) on z1 when cradles > 0 (else waived)
  * Chapel ("Chapel", >= 60 m^2) at wing's far end at z0
  * Stacked back stair (kind stairs) at wing end

- SERVANTS' WING running north round its own KITCHEN COURT:
  * Service Court (kind kitchen_court, name "Service Court", 12-14.5 m)
  * Ring of service rooms at z0:
    - Kitchen (key "kitchen", large 9 x 9)
    - Servery (kind servery, connects kitchen to great hall)
    - Still Room (kind still_room)
    - Dairy (kind dairy)
    - Larder (kind larder)
    - Buttery (kind buttery)
    - Pantry (kind pantry)
    - Servants' Hall (kind servants_hall, name "Servants' Hall")
    - Steward's Office (kind steward_room)
    - Laundry (kind laundry)
    - Bakehouse (kind bakehouse)
    - Brewhouse (kind brewhouse)
    - Counting House (kind counting, name "Counting House")
  * Every ring room doors to Service Court
  * z1 over ring: servant dormitories (one per requirement; ALWAYS >= 1 "Servants' Dormitory")
    and steward/butler lodging
  * Stacked service stair reaching basement, z0, z1, z2

- FORECOURT (SOUTH):
  * Courtyard (key "courtyard", name "Courtyard", kind courtyard) and Inner Court (kind inner_court) each <= 40 m
  * Flanked on west by West South Wing (suites off passage)
  * Closed on south by GATE BLOCK:
    - Gate Passage (key "gate_passage", name "Gate Passage" = ENTRANCE on south-most edge)
    - Porter's Lodge (kind porter_lodge)
    - Guard Room (kind guard_room)
    - Gaol (kind gaol, locked gate dc 15 off guard room)
    - Barracks (kind barracks, garrison bunks; two rooms if bunks > 8)
    - Armoury (kind armoury)
    - Mews (kind mews)
    - Stables (kind stables)

- PLEASANCE (NORTH):
  * Pleasance (kind pleasance, name "Pleasance", open-air room) between northern arms
  * Doored from Library rear, center stair/foyer

- BATTLEMENTS: waived with reason "a palace, not a fortress"

ROLLS in strict fixed order:
  1. mirror: rng.random() < 0.5
  2. s_pref: rng.choice((2, 2, 3))
  3. block sizes: d_cr, l_cr, w_wing, l_south, l_north, side_kc, d_gate, w_gate
  4. family_wing_side: rng.choice(("E", "W"))
  5. optional rooms: drawn by weights in sorted order
  6. style: tint, moat (p 0.2), tower_shape, quirks, faith
  7. wing_angle: rng.choice((-45.0, 45.0)) — WHICH SIDE the family wing
     leaves by; how far off the tower's own face it runs is a crc on a
     weighted 20-60 degree spread, with a wedge ``wing_lobby_z`` between
     the tower's face and the wing's end wall
"""
from __future__ import annotations

import math
import random
from typing import Any

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W
from . import budget as _budget
from . import tower_rooms
from .arch_hplan import _hinge_deg
from .geometry import corner_drum, face_span, has_shape, hinge_tower, round_tower, shape_of
from .strips import (
    GRAMMAR_MIN_W,
    LODGING_AREA,
    RANGE_DEPTH,
    SMALL_MIN_W,
    TOWER_APOTHEM,
    Strip,
    slice_run,
    spread,
    state_area,
    state_run,
    widen,
)

HALL_W_CAP = 23.0        # the widest the great hall runs along the cross range
HALL_DEPTH_CAP = 14.5    # and the deepest that range grows to give it its area

BAND = (2, 3)

DEFAULT_OPTIONAL = {
    "bathhouse": 0.6,
    "chapel_second": 0.4,
    "closet": 0.7,
    "dairy": 0.9,
    "inner_court": 0.7,
    "kennels": 0.7,
    "kitchen_court": 0.7,
    "muniment_room": 0.6,
    "oratory": 0.7,
    "parlour": 0.9,
    "pleasance": 0.6,
    "servants_hall": 0.8,
    "smithy": 0.9,
    "stables": 0.8,
    "steward_room": 0.9,
    "still_room": 0.8,
    "study": 0.8,
    "treasury": 0.7,
    "well_chamber": 0.9,
    "withdrawing_chamber": 0.8,
}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w} if w else dict(DEFAULT_OPTIONAL)
    except Exception:
        return dict(DEFAULT_OPTIONAL)


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Solve a Palace-House castle layout in local coordinates.
    Assemble finishes it: mirrors if _mirror, centres bbox on origin, and
    stamps windows/outer from geometry."""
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
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison

    dorms = list(dorms)
    if not dorms:
        dorms = [{"kind": "servant_dorm", "label": "Servants' Dormitory",
                  "owners": [], "beds": [["Cot", 4]], "near": "kitchen", "z": None}]

    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = max(2, (len(garrison) + 1) // 2)

    # 1. mirror (consumed by assemble, never here)
    mirror = rng.random() < 0.5

    # 2. s_pref: band (2, 3)
    s_pref = rng.choice((2, 2, 3))
    storeys = s_pref

    # 3. block sizes drawn from bands
    _d_cr_roll = round(rng.uniform(13.0, 13.8), 2)
    l_cr = round(rng.uniform(52.0, 55.0), 2)
    _w_wing_roll = round(rng.uniform(8.0, 8.8), 2)
    # WEIGHTED SIZES: the two wing lengths keep their draws and get the
    # grammar's +/- 30 % stretch with the long tail toward long, so a palace
    # can have a short south wing or a sprawling one. (The 45-degree arm is
    # still capped at 22 m below -- the cap is a law, the stretch only ever
    # shortens it.)
    l_south = round(widen(rng.uniform(25.0, 28.0), 25.0, 28.0), 2)
    l_north = round(widen(rng.uniform(21.0, 22.0), 21.0, 22.0), 2)
    side_kc = round(rng.uniform(12.0, 14.5), 2)
    d_gate = round(rng.uniform(5.5, 6.5), 2)
    w_gate = round(rng.uniform(3.8, 4.4), 2)

    # Grow wing lengths if chamber demand requires extra run (storey trade)
    all_chambers = list(chambers)
    n_chambers = len(all_chambers)
    req_run = sum(CHAMBER_PREF_W.get(c["kind"], 4.0) for c in all_chambers)
    # (2) Cap the 45-degree arm at 22 m: never lengthen the arm
    l_north = min(22.0, l_north)
    # (3) House overflow on wing's z2; if still short, in square wing (l_south)
    want_wing_z2 = (storeys == 3) or (n_chambers > 13) or (req_run > 50.0)
    if not (storeys == 3) and (n_chambers > 17 or req_run > 70.0):
        extra = max(n_chambers - 17, (req_run - 70.0) / 4.0) * 1.5
        l_south = min(36.0, l_south + extra)

    # 4. family-wing side: "E" (east) or "W" (west)
    family_wing_side = rng.choice(("E", "W"))

    # 5. optional rooms (closet drawn to preserve roll sequence, but no closet room generated)
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights[k] for k in sorted(weights)}

    # 6. style (as arch_tower; moat p 0.2)
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.2,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    # 7. wing angle: -45 or +45 degrees
    wing_angle = float(rng.choice((-45.0, 45.0)))

    # Central Range depth: 11.5 m gives 4.5 m Long Gallery on south + 7.0 m State Suite / Library on north
    # matching exactly the 7.0 m face of the octagonal Hinge Tower
    d_cr = 11.5
    wing_depth = 7.0
    # THE WEST WING'S DEPTH was a dead roll and a hard 7.0: every palace in
    # the realm had the same service wing. It now spends that roll on the
    # grammar's range-depth spread (6.4-9.0, peak 7.4). The hinge tower's
    # 7.0 m face is untouched -- the octagon's apothem is cut to it.
    w_wing = round(spread(_w_wing_roll, 8.0, 8.8, RANGE_DEPTH), 2)

    w_screens = 2.4
    # THE HALL IS SIZED BY TIER (strips.STATE_ROOM_AREA). Its width is
    # capped: the cross range is the court's own side and a 40 m hall would
    # push the vestibule off the courtyard it opens onto — past the cap the
    # hall takes its area from the range's DEPTH instead.
    min_hall_area = state_area("great_hall", tier, LODGING_AREA)
    min_hall_w = round(min(min_hall_area / d_cr, HALL_W_CAP), 3)
    d_cr = round(max(d_cr, min(HALL_DEPTH_CAP, min_hall_area / max(min_hall_w, 1.0))), 2)
    hall_w = max(min_hall_w + 0.2, 14.0)
    stair_w = 5.0
    stair_d = 4.0

    east_span = 24.0
    needed_l_cr = round(w_screens + hall_w + stair_w + east_span, 2)
    l_cr = max(l_cr, needed_l_cr)

    # Central range coordinate bounds
    x_cr_w = -round(l_cr / 2.0, 3)
    x_cr_e = round(l_cr / 2.0, 3)
    y_cr_s = 0.0
    y_cr_n = d_cr

    # 12-gon Hinge Tower centre: apothem = 9.0 m (18 m across, faces every 30 deg)
    # Face 180 lies at x = x_cr_e, running y from cy - 2.41 to cy + 2.41
    apothem = 9.0
    cx_tower = round(x_cr_e + apothem, 3)
    cy_tower = 8.0

    y_gate_s = -round(l_south + d_gate, 3)
    y_gate_n = -l_south

    w_pass = 2.2
    x_gate_w = round(x_cr_w - w_wing, 3)
    x_gate_e = x_cr_e

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    # --- Courts ---
    # 1. South Forecourt: split at x = 0 into Courtyard (west) and Inner Court (east)
    # so neither court exceeds the 40.0 m nav cap
    court_w = [x_cr_w, -l_south, 0.0, 0.0]
    court_e = [0.0, -l_south, x_cr_e, 0.0]
    d.room("courtyard", "Courtyard", 0, court_w, "courtyard", windows="none")
    d.room("inner_court", "Inner Court", 0, court_e, "inner_court", windows="none")
    d.door("courtyard", "inner_court")

    # 2. Pleasance (garden on north between wings, <= 40 m)
    y_fam_n = round(y_cr_n + l_north, 3)
    p_x2 = x_cr_e
    p_x0 = round(max(x_cr_w, p_x2 - 38.0), 3)
    pleasance_rect = [p_x0, y_cr_n, p_x2, y_fam_n]
    d.room("pleasance", "Pleasance", 0, pleasance_rect, "pleasance", windows="none")

    # 3. Kitchen Court (Service Court, side_kc x side_kc)
    w_serv_e = 6.0
    w_serv_w = 6.0
    x_kc_e = round(x_cr_w - w_serv_e, 3)
    x_kc_w = round(x_kc_e - side_kc, 3)
    x_svc_w = round(x_kc_w - w_serv_w, 3)

    d_kitch = 9.0
    y_kc_s = round(y_cr_n + d_kitch, 3)
    y_kc_n = round(y_kc_s + side_kc, 3)
    d_serv_n = 5.0
    y_svc_n = round(y_kc_n + d_serv_n, 3)

    kitchen_court_rect = [x_kc_w, y_kc_s, x_kc_e, y_kc_n]
    d.room("kitchen_court", "Service Court", 0, kitchen_court_rect, "kitchen_court", windows="none")

    courts = [court_w, court_e, pleasance_rect, kitchen_court_rect]

    # --- Gate Block z0 (between south wing tips) ---
    x_g0 = -round(w_gate / 2.0, 3)
    x_g1 = round(w_gate / 2.0, 3)
    d.room("gate_passage", "Gate Passage", 0, [x_g0, y_gate_s, x_g1, y_gate_n], "gate_passage")

    # West of gate passage: guard room, gaol, barracks
    x_guard_w = round(x_g0 - 5.5, 3)
    x_gaol_w = round(x_guard_w - 4.0, 3)
    d.room("guard_room", "Guard Room", 0, [x_guard_w, y_gate_s, x_g0, y_gate_n], "guard_room",
           beds=[("Bunk Bed", min(bunks, 4))], owners=garrison[:8], privacy=1)
    d.room("gaol", "Gaol", 0, [x_gaol_w, y_gate_s, x_guard_w, y_gate_n], "gaol", privacy=2)

    if bunks > 8:
        mid_b = round((x_gate_w + x_gaol_w) / 2.0, 3)
        rem_garrison = garrison[8:]
        half_n = (len(rem_garrison) + 1) // 2
        garr_1 = rem_garrison[:half_n]
        garr_2 = rem_garrison[half_n:]
        bunks_1 = max(1, (len(garr_1) + 1) // 2)
        bunks_2 = max(1, (len(garr_2) + 1) // 2)
        d.room("barracks", "Garrison Barracks", 0, [mid_b, y_gate_s, x_gaol_w, y_gate_n], "barracks",
               beds=[("Bunk Bed", bunks_1)], owners=garr_1, privacy=1)
        d.room("barracks_2", "Lower Barracks", 0, [x_gate_w, y_gate_s, mid_b, y_gate_n], "barracks",
               beds=[("Bunk Bed", bunks_2)], owners=garr_2, privacy=1)
        d.door("barracks_2", "courtyard")
    else:
        rem_garrison = garrison[8:]
        bunks_rem = max(1, (len(rem_garrison) + 1) // 2)
        d.room("barracks", "Garrison Barracks", 0, [x_gate_w, y_gate_s, x_gaol_w, y_gate_n], "barracks",
               beds=[("Bunk Bed", bunks_rem)], owners=rem_garrison, privacy=1)

    # East of gate passage: porter lodge, armoury, mews, stables
    stables_w = min(8.0, round((x_gate_e - x_g1) * 0.32, 2))
    x_stables_w = round(x_gate_e - stables_w, 3)
    span_other_gate = (x_stables_w - x_g1) / 3.0
    x_port_e = round(x_g1 + span_other_gate, 3)
    x_arm_e = round(x_port_e + span_other_gate, 3)
    d.room("porter_lodge", "Porter's Lodge", 0, [x_g1, y_gate_s, x_port_e, y_gate_n], "porter_lodge")
    d.room("armoury", "Armoury", 0, [x_port_e, y_gate_s, x_arm_e, y_gate_n], "armoury")
    d.room("mews", "Mews", 0, [x_arm_e, y_gate_s, x_stables_w, y_gate_n], "mews")
    d.room("stables", "Stables", 0, [x_stables_w, y_gate_s, x_gate_e, y_gate_n], "stables")

    d.door("gate_passage", "courtyard")
    d.door("gate_passage", "inner_court")
    d.door("gate_passage", "guard_room")
    d.door("gate_passage", "porter_lodge")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
    d.door("guard_room", "courtyard")
    d.door("barracks", "courtyard")
    d.door("porter_lodge", "inner_court")
    d.door("armoury", "inner_court")
    d.door("mews", "inner_court")
    d.door("stables", "inner_court")

    # --- Central Range z0 ---
    x_screens_e = round(x_cr_w + w_screens, 3)
    x_stair_0 = round(x_screens_e + hall_w, 3)
    x_stair_1 = round(x_stair_0 + stair_w, 3)
    stair_great_rect = [x_stair_0, round(d_cr - stair_d, 3), x_stair_1, d_cr]

    d.room("screens", "Screens Passage", 0, [x_cr_w, 0.0, x_screens_e, d_cr], "mural_passage")
    d.room("great_hall", "Great Hall", 0, [x_screens_e, 0.0, x_stair_0, d_cr], "great_hall", fancy=2)
    d.room("stairs_great_0", "Great Stairs", 0, stair_great_rect, "stairs")
    d.room("vestibule", "Grand Vestibule", 0, [x_stair_0, 0.0, x_stair_1, round(d_cr - stair_d, 3)], "antechamber")

    # East of Great Stair on z0:
    # East Hall Passage on south front [0.0, 4.5] connects to inner court and state rooms
    d.room("corridor_cr_0", "East Hall Passage", 0, [x_stair_1, 0.0, x_cr_e, 4.5], "mural_passage")
    d.door("vestibule", "corridor_cr_0")
    d.door("corridor_cr_0", "inner_court")

    # State enfilade on north [4.5, 11.5]: parlour, withdrawing_chamber, library
    # Library's east wall runs y in [4.5, 11.5] at x_cr_e, EXACTLY flush with Tower Face 180
    z0_east_rooms = []
    if opt.get("parlour"):
        z0_east_rooms.append(("parlour", "Great Parlour", "parlour", 1))
    if opt.get("withdrawing_chamber"):
        z0_east_rooms.append(("withdrawing_chamber", "Withdrawing Chamber", "withdrawing_chamber", 1))

    lib_w = 9.5
    lib_x0 = round(x_cr_e - lib_w, 3)
    d.room("library", "Library", 0, [lib_x0, 4.5, x_cr_e, d_cr], "library", fancy=1)
    d.door("corridor_cr_0", "library")
    d.door("library", "pleasance")

    # Ensure rooms do not exceed aspect ratio (depth is 7.0 m, so max length 11.0 m)
    if not z0_east_rooms:
        z0_east_rooms = [("parlour", "Great Parlour", "parlour", 1),
                         ("withdrawing_chamber", "Withdrawing Chamber", "withdrawing_chamber", 1)]
    elif len(z0_east_rooms) == 1 and (lib_x0 - x_stair_1) > 11.0:
        if z0_east_rooms[0][0] == "parlour":
            z0_east_rooms.append(("withdrawing_chamber", "Withdrawing Chamber", "withdrawing_chamber", 1))
        else:
            z0_east_rooms.insert(0, ("parlour", "Great Parlour", "parlour", 1))

    span_other = (lib_x0 - x_stair_1) / len(z0_east_rooms)
    prev_key = "vestibule"
    for i, (rkey, rname, rkind, rfancy) in enumerate(z0_east_rooms):
        rx0 = round(x_stair_1 + i * span_other, 3)
        rx1 = round(x_stair_1 + (i + 1) * span_other, 3) if i + 1 < len(z0_east_rooms) else lib_x0
        d.room(rkey, rname, 0, [rx0, 4.5, rx1, d_cr], rkind, fancy=rfancy)
        d.door(prev_key, rkey)
        d.door("corridor_cr_0", rkey)
        prev_key = rkey
    d.door(prev_key, "library")

    # Doors in Central Range z0:
    d.door("screens", "courtyard")
    d.door("screens", "great_hall")
    d.door("great_hall", "courtyard")
    d.door("great_hall", "vestibule")
    d.door("vestibule", "courtyard")
    d.door("vestibule", "stairs_great_0")
    d.door("stairs_great_0", "pleasance")

    # --- Central Range z1 ---
    # Long Gallery across south front: 4.5 m deep, l_cr length <= 40 m
    d.room("long_gallery", "Long Gallery", 1, [x_cr_w, 0.0, x_cr_e, 4.5], "long_gallery", fancy=2)
    d.room("stairs_great_1", "Great Stairs", 1, stair_great_rect, "stairs")
    d.stairs.append(["stairs_great_0", "stairs_great_1"])
    d.room("stair_landing", "Stair Landing", 1, [x_stair_0, 4.5, x_stair_1, round(d_cr - stair_d, 3)], "antechamber")
    d.door("long_gallery", "stair_landing")
    d.door("stair_landing", "stairs_great_1")

    # Over hall end: War Room and Council Hall
    mid_w = round((x_cr_w + x_stair_0) / 2.0, 3)
    d.room("war_room", "War Room", 1, [x_cr_w, 4.5, mid_w, d_cr], "war_room", privacy=2)
    d.room("council", "The Council Hall", 1, [mid_w, 4.5, x_stair_0, d_cr], "council", fancy=2)
    d.door("war_room", "long_gallery")
    d.door("war_room", "council")
    d.door("council", "long_gallery")
    d.door("council", "stair_landing")

    # State suite east of stair in enfilade (7.0 m deep in y in [4.5, 11.5]):
    # Great Chamber, Ante-Chamber, Presence Chamber, Audience Chamber.
    # Audience Chamber's east wall runs y in [4.5, 11.5] at x_cr_e, EXACTLY flush with Tower Face 180.
    z1_east_bays = [
        ("great_chamber", "Great Chamber", "great_chamber", 2),
        ("antechamber", "Ante-Chamber", "antechamber", 0),
        ("state_chamber_presence", "Presence Chamber", "state_chamber", 2),
        ("state_chamber_audience", "Audience Chamber", "state_chamber", 2),
    ]
    n_bays = len(z1_east_bays)
    span_bay_w = (x_cr_e - x_stair_1) / n_bays
    prev_z1 = "stair_landing"
    for i, (rkey, rname, rkind, rfancy) in enumerate(z1_east_bays):
        rx0 = round(x_stair_1 + i * span_bay_w, 3)
        rx1 = round(x_stair_1 + (i + 1) * span_bay_w, 3) if i + 1 < n_bays else x_cr_e

        if rkey == "state_chamber_presence" and opt.get("study"):
            y_st = round(d_cr - 2.8, 3)
            d.room(rkey, rname, 1, [rx0, 4.5, rx1, y_st], rkind, fancy=rfancy)
            d.room("study", "Study", 1, [rx0, y_st, rx1, d_cr], "study", privacy=1)
            d.door(rkey, "study")
        else:
            kwargs = {"fancy": rfancy} if rfancy else {}
            d.room(rkey, rname, 1, [rx0, 4.5, rx1, d_cr], rkind, **kwargs)

        d.door(prev_z1, rkey)
        d.door(rkey, "long_gallery")
        prev_z1 = rkey

    # --- Central Range z2 (if storeys == 3) ---
    if storeys == 3:
        d.room("stairs_great_2", "Great Stairs", 2, stair_great_rect, "stairs")
        d.stairs.append(["stairs_great_1", "stairs_great_2"])
        d.room("stair_landing_2", "Upper Stair Landing", 2, [x_stair_0, 4.5, x_stair_1, round(d_cr - stair_d, 3)], "antechamber")
        d.door("stair_landing_2", "stairs_great_2")

        # East of stair: Upper State Gallery meeting Face 180 of Tower
        d.room("gallery_cr_2", "Upper State Gallery", 2, [x_stair_1, 4.5, x_cr_e, d_cr], "mural_passage")
        d.door("stair_landing_2", "gallery_cr_2")

        # West of stair: Upper Hall Gallery
        d.room("upper_hall_2", "Upper Hall Gallery", 2, [x_cr_w, 4.5, x_stair_0, d_cr], "mural_passage")
        d.door("upper_hall_2", "stair_landing_2")

    # --- Central Range Basement z -1 ---
    d.room("stairs_great_-1", "Great Stairs", -1, stair_great_rect, "stairs")
    d.stairs.append(["stairs_great_-1", "stairs_great_0"])

    d.room("stair_vault", "Stair Vault", -1, [x_stair_0, 0.0, x_stair_1, round(d_cr - stair_d, 3)], "undercroft")
    d.room("undercroft", "Undercroft", -1, [x_cr_w, 0.0, x_stair_0, d_cr], "undercroft")
    if opt.get("treasury"):
        mid_e = round((x_stair_1 + x_cr_e) / 2.0, 3)
        d.room("wine_cellar", "Wine Cellar", -1, [x_stair_1, 0.0, mid_e, d_cr], "wine_cellar")
        d.room("treasury", "Treasury", -1, [mid_e, 0.0, x_cr_e, d_cr], "treasury", privacy=3)
        d.door("wine_cellar", "treasury", locked=True, dc=18, kind="gate")
    else:
        d.room("wine_cellar", "Wine Cellar", -1, [x_stair_1, 0.0, x_cr_e, d_cr], "wine_cellar")

    d.door("stairs_great_-1", "stair_vault")
    d.door("stair_vault", "undercroft")
    d.door("stair_vault", "wine_cellar")

    # --- Service Stair (stacked 4.0 x 4.5 at [x_cr_w - 4.0, 0.0, x_cr_w, 4.5]) ---
    stair_svc_rect = [round(x_cr_w - 4.0, 3), 0.0, x_cr_w, 4.5]
    d.room("stairs_svc_0", "Service Stairs", 0, stair_svc_rect, "stairs")
    d.room("stairs_svc_1", "Service Stairs", 1, stair_svc_rect, "stairs")
    d.stairs.append(["stairs_svc_0", "stairs_svc_1"])
    d.room("stairs_svc_-1", "Service Stairs", -1, stair_svc_rect, "stairs")
    d.stairs.append(["stairs_svc_-1", "stairs_svc_0"])

    d.door("stairs_svc_-1", "undercroft")
    d.door("long_gallery", "stairs_svc_1")
    d.door("screens", "stairs_svc_0")

    if storeys == 3:
        d.room("stairs_svc_2", "Service Stairs", 2, stair_svc_rect, "stairs")
        d.stairs.append(["stairs_svc_1", "stairs_svc_2"])

    # --- Service end suite at z0: Buttery, Pantry, Servery beside Screens ---
    # Sliced in 6.0 x 7.0 m block [x_kc_e, 4.5, x_cr_w, d_cr]:
    # Servery along east (3.0 x 7.0 m), Buttery (3.0 x 3.5 m) and Pantry (3.0 x 3.5 m) along west
    mid_x_serv = round((x_kc_e + x_cr_w) / 2.0, 3)
    mid_y_serv = round((4.5 + d_cr) / 2.0, 3)
    d.room("buttery", "Buttery", 0, [x_kc_e, 4.5, mid_x_serv, mid_y_serv], "buttery")
    d.room("pantry", "Pantry", 0, [x_kc_e, mid_y_serv, mid_x_serv, d_cr], "pantry")
    d.room("servery", "Servery", 0, [mid_x_serv, 4.5, x_cr_w, d_cr], "servery")

    d.door("screens", "servery")
    d.door("servery", "buttery")
    d.door("servery", "pantry")

    # --- Servants' Wing z0 around Kitchen Court ---
    # South range: kitchen + optional still_room
    x_kitch_e = x_cr_w
    if opt.get("still_room"):
        x_split_s = round((x_svc_w + x_kitch_e) / 2.0, 3)
        d.room("still_room", "Still Room", 0, [x_svc_w, d_cr, x_split_s, y_kc_s], "still_room")
        d.room("kitchen", "Kitchen", 0, [x_split_s, d_cr, x_kitch_e, y_kc_s], "kitchen")
        d.door("still_room", "kitchen_court")
        d.door("still_room", "kitchen")
    else:
        d.room("kitchen", "Kitchen", 0, [x_svc_w, d_cr, x_kitch_e, y_kc_s], "kitchen")

    d.door("servery", "kitchen")
    d.door("kitchen", "kitchen_court")

    # West range: Bakehouse, Brewhouse, Laundry
    y_b0 = y_kc_s
    y_b1 = round(y_kc_s + side_kc / 3.0, 3)
    y_b2 = round(y_kc_s + 2.0 * side_kc / 3.0, 3)
    y_b3 = y_kc_n
    d.room("bakehouse", "Bakehouse", 0, [x_svc_w, y_b0, x_kc_w, y_b1], "bakehouse")
    d.room("brewhouse", "Brewhouse", 0, [x_svc_w, y_b1, x_kc_w, y_b2], "brewhouse")
    d.room("laundry", "Laundry", 0, [x_svc_w, y_b2, x_kc_w, y_b3], "laundry")
    d.door("bakehouse", "kitchen_court")
    d.door("brewhouse", "kitchen_court")
    d.door("laundry", "kitchen_court")

    # North range: Dairy (optional), Larder
    north_serv = []
    if opt.get("dairy"):
        north_serv.append(("dairy", "Dairy", "dairy"))
    north_serv.append(("larder", "Larder", "larder"))

    corner_k, corner_n, corner_kind = north_serv[0]
    rem_north = north_serv[1:]
    if rem_north:
        n_total = len(north_serv)
        span0 = round(side_kc / n_total, 3)
        x_c_end = round(x_kc_w + span0, 3)
        d.room(corner_k, corner_n, 0, [x_svc_w, y_kc_n, x_c_end, y_svc_n], corner_kind)
        d.door(corner_k, "kitchen_court")

        n_rem = len(rem_north)
        span_rem = (x_kc_e - x_c_end) / n_rem
        for i, (rkey, rname, rkind) in enumerate(rem_north):
            rx0 = round(x_c_end + i * span_rem, 3)
            rx1 = round(x_c_end + (i + 1) * span_rem, 3) if i + 1 < n_rem else x_kc_e
            d.room(rkey, rname, 0, [rx0, y_kc_n, rx1, y_svc_n], rkind)
            d.door(rkey, "kitchen_court")
    else:
        d.room(corner_k, corner_n, 0, [x_svc_w, y_kc_n, x_kc_e, y_svc_n], corner_kind)
        d.door(corner_k, "kitchen_court")

    # East range: Servants' Hall (optional), Steward's Office (optional), Counting House
    east_serv = []
    if opt.get("servants_hall"):
        east_serv.append(("servants_hall", "Servants' Hall", "servants_hall"))
    if opt.get("steward_room"):
        east_serv.append(("steward_room", "Steward's Office", "steward_room"))
    east_serv.append(("counting", "Counting House", "counting"))
    n_es = len(east_serv)
    span_es_h = side_kc / n_es
    for i, (rkey, rname, rkind) in enumerate(east_serv):
        ry0 = round(y_kc_s + i * span_es_h, 3)
        ry1 = round(y_kc_s + (i + 1) * span_es_h, 3) if i + 1 < n_es else y_kc_n
        d.room(rkey, rname, 0, [x_kc_e, ry0, x_cr_w, ry1], rkind)
        d.door(rkey, "kitchen_court")

    # --- Servants' Wing z1: Dormitories & Lodgings ---
    d.room("corridor_svc_1", "Service Gallery", 1, [x_kc_e, 4.5, x_cr_w, y_kc_n], "mural_passage")
    d.door("stairs_svc_1", "corridor_svc_1")
    d.door("war_room", "corridor_svc_1")

    # Servant dormitories from dem.dorms
    for i, req in enumerate(dorms):
        dorm_key = f"servant_dorm_{i}"
        dorm_name = _chamber_name(req, names, themes, theme_i) or req.get("label") or "Servants' Dormitory"
        for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
            if word.lower() in dorm_name.lower():
                dorm_name = dorm_name.replace(word, "Chamber")
        if i == 0:
            d_rect = [x_kc_w, d_cr, x_kc_e, y_kc_s]
        elif i == 1:
            d_rect = [x_svc_w, d_cr, x_kc_w, y_kc_s]
        elif i == 2:
            d_rect = [x_svc_w, y_kc_s, x_kc_w, y_kc_n]
        else:
            d_rect = [x_kc_w, y_kc_n, x_kc_e, y_svc_n]

        d.room(dorm_key, dorm_name, 1, d_rect, "servant_dorm",
               beds=[tuple(b) for b in req.get("beds", [["Cot", 4]])],
               owners=req.get("owners", []), privacy=1)
        if i == 0:
            d.door("corridor_svc_1", dorm_key)
        else:
            d.door(f"servant_dorm_{i - 1}", dorm_key)

    # Butler's / Steward's chamber at z1 in east range
    d.room("butler_chamber", "Butler's Chamber", 1, [x_kc_e, y_kc_n, x_cr_w, y_svc_n], "officer_chamber",
           beds=[("Bed", 1)], privacy=2)
    d.door("corridor_svc_1", "butler_chamber")

    # --- 12-GON HINGE TOWER & ROTATED FAMILY WING ---
    tower_poly, tower_rect = hinge_tower(cx_tower, cy_tower, apothem, 12)
    # Narrowed / shifted in x to clear the wing at 60 deg
    stair_tower_rect = [round(cx_tower - 2.4, 3), round(cy_tower + apothem, 3),
                        round(cx_tower + 1.2, 3), round(cy_tower + apothem + 4.0, 3)]

    # Face where the Family Wing leaves the tower: the side is the rng's
    # draw, the angle snapped to a 12-gon face (30, 60 deg).
    hinge_deg = _hinge_deg(seed, "palace")
    wing_deg = (360.0 - hinge_deg) if wing_angle < 0 else hinge_deg
    style["hinge_deg"] = hinge_deg
    span_wing = face_span(cx_tower, cy_tower, apothem, 12, wing_deg)
    face_mid = (round((span_wing[0][0] + span_wing[1][0]) / 2.0, 3),
                round((span_wing[0][1] + span_wing[1][1]) / 2.0, 3))
    rad = math.radians(wing_deg)
    cos_a, sin_a = round(math.cos(rad), 4), round(math.sin(rad), 4)

    wing_strip = Strip(key="fam", origin=face_mid, axis=(cos_a, sin_a), depth=wing_depth, run=(0.0, l_north))

    # Hinge Tower z0: Tower Lobby (kind antechamber)
    d.room("tower_lobby_0", "Tower Lobby", 0, tower_rect, "antechamber")
    d.by_key["tower_lobby_0"]["poly"] = tower_poly
    d.room("stairs_tower_0", "Tower Stairs", 0, stair_tower_rect, "stairs")
    d.door("library", "tower_lobby_0")
    d.door("tower_lobby_0", "stairs_tower_0")

    # Hinge Tower z1: Solar with Garderobe attached to Face 0 (east)
    lord_owners = list((lord_req or {}).get("owners", []))
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    d.room("solar", solar_name, 1, tower_rect, "family_chamber",
           beds=lord_beds, owners=lord_owners, cradles=lord_cradles, privacy=3, fancy=2)
    d.by_key["solar"]["poly"] = tower_poly

    # Shortened in y to clear the wing at 30 and 330 deg
    gard_rect = [round(cx_tower + apothem, 3), round(cy_tower - 1.3, 3),
                 round(cx_tower + apothem + 2.5, 3), round(cy_tower + 1.3, 3)]
    d.room("garderobe", "Garderobe", 1, gard_rect, "garderobe")
    d.door("solar", "garderobe")

    d.room("stairs_tower_1", "Tower Stairs", 1, stair_tower_rect, "stairs")
    d.stairs.append(["stairs_tower_0", "stairs_tower_1"])
    d.door("state_chamber_audience", "solar")
    d.door("solar", "stairs_tower_1")

    # Hinge Tower z2 (if storeys == 3 or wing has z2): Great Chamber
    if storeys == 3 or want_wing_z2:
        d.room("tower_chamber_2", "Upper Great Chamber", 2, tower_rect, "great_chamber", fancy=2)
        d.by_key["tower_chamber_2"]["poly"] = tower_poly
        d.room("stairs_tower_2", "Tower Stairs", 2, stair_tower_rect, "stairs")
        d.stairs.append(["stairs_tower_1", "stairs_tower_2"])
        d.door("tower_chamber_2", "stairs_tower_2")
        if storeys == 3:
            d.door("gallery_cr_2", "tower_chamber_2")

    # Family Wing geometry:
    # Back stairs at far end: [u_stair_0, l_north] x [-3.5, 0.0]
    u_stair_0 = round(l_north - 3.5, 3)
    u_chapel_1 = u_stair_0
    u_chapel_0 = 6.0

    # Chapel on z0 at far end of wing: [u_chapel_0, u_chapel_1] x [-3.5, 3.5] (63 m^2 >= 60 m^2)
    chap_fields = wing_strip.room_fields(u_chapel_0, -3.5, u_chapel_1, 3.5)
    d.room("chapel", "Chapel", 0, chap_fields["rect"], "chapel", fancy=2)
    d.by_key["chapel"].update(chap_fields)

    # Back stairs stacked across storeys (up to z2 if wing has 3rd storey)
    fam_storeys = 3 if want_wing_z2 else storeys
    for z in range(fam_storeys):
        stair_b_fields = wing_strip.room_fields(u_stair_0, -3.5, l_north, 0.0)
        d.room(f"stairs_back_{z}", "Back Stairs", z, stair_b_fields["rect"], "stairs")
        d.by_key[f"stairs_back_{z}"].update(stair_b_fields)
        if z > 0:
            d.stairs.append([f"stairs_back_{z - 1}", f"stairs_back_{z}"])

    d.door("chapel", "stairs_back_0")

    # Passages in rotated Family Wing along court-facing side (v in [-3.5, -1.3])
    pass_0_fields = wing_strip.room_fields(0.0, -3.5, u_chapel_0, -1.3)
    d.room("passage_fam_0", "Family Wing Passage", 0, pass_0_fields["rect"], "mural_passage")
    d.by_key["passage_fam_0"].update(pass_0_fields)
    d.door("tower_lobby_0", "passage_fam_0")
    d.door("passage_fam_0", "chapel")

    pass_1_fields = wing_strip.room_fields(0.0, -3.5, u_stair_0, -1.3)
    d.room("passage_fam_1", "Family Wing Gallery", 1, pass_1_fields["rect"], "mural_passage")
    d.by_key["passage_fam_1"].update(pass_1_fields)
    d.door("solar", "passage_fam_1")
    d.door("passage_fam_1", "stairs_back_1")

    if want_wing_z2:
        pass_2_fields = wing_strip.room_fields(0.0, -3.5, u_stair_0, -1.3)
        d.room("passage_fam_2", "Upper Family Wing Gallery", 2, pass_2_fields["rect"], "mural_passage")
        d.by_key["passage_fam_2"].update(pass_2_fields)
        d.door("tower_chamber_2", "passage_fam_2")
        d.door("passage_fam_2", "stairs_back_2")

    # Wardrobe & Nursery in Family Wing z1 off Solar (5.5-6.5 m wide)
    ward_w = 5.5
    ward_fields = wing_strip.room_fields(0.0, -1.3, ward_w, 3.5)
    d.room("wardrobe", "Wardrobe", 1, ward_fields["rect"], "wardrobe")
    d.by_key["wardrobe"].update(ward_fields)
    d.door("solar", "wardrobe")
    d.door("wardrobe", "passage_fam_1")

    waives = ["battlements"]
    total_cradles = sum(int(r.get("cradles", 0) or 0) for r in manifest.get("requirements", []))
    nursery_placed = False
    if total_cradles > 0:
        if "solar" in d.by_key:
            d.by_key["solar"]["cradles"] = 0
        nurs_w = 5.5
        nurs_fields = wing_strip.room_fields(ward_w, -1.3, ward_w + nurs_w, 3.5)
        d.room("nursery", "Nursery", 1, nurs_fields["rect"], "nursery",
               beds=[("Trundle Bed", 1)], cradles=total_cradles, privacy=3)
        d.by_key["nursery"].update(nurs_fields)
        d.door("wardrobe", "nursery")
        d.door("nursery", "passage_fam_1")
        u_fam1_start = ward_w + nurs_w
        nursery_placed = True
    else:
        waives.append("nursery")
        u_fam1_start = ward_w

    # --- West South Wing (flanking forecourt on west) ---
    d.room("passage_sw_0", "West South Passage", 0, [round(x_cr_w - w_pass, 3), -l_south, x_cr_w, 0.0], "mural_passage")
    d.door("passage_sw_0", "courtyard")
    d.door("passage_sw_0", "stairs_svc_0")
    d.door("passage_sw_0", "barracks" if bunks <= 8 else "barracks_2")

    d.room("passage_sw_1", "West South Gallery", 1, [round(x_cr_w - w_pass, 3), -l_south, x_cr_w, 0.0], "mural_passage")
    d.door("passage_sw_1", "stairs_svc_1")

    if storeys == 3:
        d.room("passage_sw_2", "Upper West South Gallery", 2, [round(x_cr_w - w_pass, 3), -l_south, x_cr_w, 0.0], "mural_passage")
        d.door("passage_sw_2", "stairs_svc_2")

    # --- Slice Chamber Suites in Wing Strips ---
    # Family Wing chambers along v in [-1.3, 3.5], West South Wing chambers along x in [x_cr_w - w_wing, x_cr_w - w_pass]
    strips_to_slice = [
        (1, "fam", u_fam1_start, u_stair_0),
        (1, "sw", -l_south, 0.0),
    ]
    if want_wing_z2:
        strips_to_slice.append((2, "fam", 0.0, u_stair_0))
    if storeys == 3:
        strips_to_slice.append((2, "sw", -l_south, 0.0))
    strips_to_slice.extend([
        (0, "fam", 0.0, u_chapel_0),
        (0, "sw", -l_south, 0.0),
    ])

    req_queue = list(all_chambers)
    suite_idx = 0
    spilled_owners = []

    for z, wing, ya, yb in strips_to_slice:
        total_l = round(yb - ya, 3)
        if wing == "fam":
            strip_depth = round(3.5 - (-1.3), 3)
            w_base = 5.8
            min_w = 5.5
        else:
            strip_depth = round(w_wing - w_pass, 3)
            w_base = max(4.0, round(0.56 * strip_depth, 2))
            min_w = w_base
        if total_l < min_w:
            continue

        strip_items = []
        wants = []
        while req_queue:
            nxt = req_queue[0]
            w = max(CHAMBER_PREF_W.get(nxt["kind"], w_base), w_base)
            if sum(wants) + w <= total_l:
                wants.append(w)
                strip_items.append(req_queue.pop(0))
            else:
                break

        rem = total_l - sum(wants)
        n_guest = int(rem / w_base)
        if not strip_items and n_guest == 0 and total_l >= min_w:
            n_guest = 1
        for _ in range(n_guest):
            wants.append(min(w_base, total_l))
            strip_items.append(None)

        # THE PROPORTION LAW IS A CEILING ON A CELL'S WIDTH. slice_run deals
        # the run's surplus evenly over the wants, so a 22 m arm with two
        # chambers in it lays two rooms 11 m wide in a 4.8 m deep strip and
        # validate_plan calls them "too skinny". Keep dealing guest chambers
        # until the average cell is inside the law.
        w_max = max(w_base, round(strip_depth / 0.56, 2))
        floor = max(GRAMMAR_MIN_W, min(min_w, 4.0))
        while wants and total_l / len(wants) > w_max and total_l / (len(wants) + 1) >= floor:
            wants.append(min(w_base, total_l))
            strip_items.append(None)

        # a cell narrower than the strip's preferred width is still a room; a
        # cell WIDER than the proportion law allows is not a room at all
        slice_min = min(min_w, round(total_l / len(wants), 3)) if wants else min_w
        spans = slice_run((ya, yb), wants, min_w=slice_min)
        if not spans:
            continue

        for (u0, u1), req in zip(spans, strip_items):
            ch_key = f"suite_ch_{suite_idx}"
            suite_idx += 1

            if req:
                name = _chamber_name(req, names, themes, theme_i)
                for word in ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard"):
                    if word.lower() in name.lower():
                        name = name.replace(word, "Chamber")
                kind = _room_role(req["kind"])
                beds = [tuple(b) for b in req.get("beds", [["Bed", 1]])]
                owners = list(req.get("owners", []))
                cradles = 0 if nursery_placed else int(req.get("cradles", 0) or 0)
                fancy = 2 if req["kind"] == "canopy_chamber" else 0
                privacy = 3 if req["kind"] == "canopy_chamber" else 2
                reserved = (req["kind"] == "guest_chamber" and not req.get("owners"))
            else:
                name = f"The {themes[theme_i[0] % len(themes)]} Room"
                theme_i[0] += 1
                kind = "guest_chamber"
                beds = [("Bed", 1)]
                owners = []
                cradles = 0
                fancy = 0
                privacy = 2
                reserved = True

            if wing == "fam":
                f_fields = wing_strip.room_fields(u0, -1.3, u1, 3.5)
                d.room(ch_key, name, z, f_fields["rect"], kind,
                       beds=beds, owners=owners, cradles=cradles,
                       privacy=privacy, fancy=fancy, reserved=reserved)
                d.by_key[ch_key].update(f_fields)
                d.door(ch_key, f"passage_fam_{z}")
            else:
                rx0, rx1 = round(x_cr_w - w_wing, 3), round(x_cr_w - w_pass, 3)
                d.room(ch_key, name, z, [rx0, u0, rx1, u1], kind,
                       beds=beds, owners=owners, cradles=cradles,
                       privacy=privacy, fancy=fancy, reserved=reserved)
                d.door(ch_key, f"passage_sw_{z}")

    # Collect any unhoused non-guest chamber owners
    for req in req_queue:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req.get("owners", []))

    # --- Pallets & Spill ---
    for p in manifest.get("pallets", []):
        role = p.get("room_role")
        target = None
        if role in d.by_key:
            target = role
        elif role in ("kitchen", "buttery", "pantry", "larder", "scullery"):
            target = "kitchen"
        elif role in ("stables", "kennels", "mews"):
            target = "stables" if "stables" in d.by_key else "mews"
        if target is None:
            target = "servants_hall" if "servants_hall" in d.by_key else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append([p.get("asset", "Straw Pallet"), int(p.get("count", 1))])
        room["owner_cids"].extend(p.get("owners", []))

    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    from db.castle_plan import house_spilled_nobles
    spilled_owners = house_spilled_nobles(d, spilled_owners, manifest)
    if spilled_owners:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Cot" if dorm_rooms else "Straw Pallet", len(spilled_owners)])
        target["owner_cids"].extend(spilled_owners)

    # --- THE HINGE TOWER'S STAIR GOES INSIDE IT ------------------------------
    # The octagon was a room already, but its stair was a 4 x 4 box bolted to
    # the north face, which is not how a hinge tower was built (the user,
    # 2026-09-21: "there were stairs next to these towers, or even in the
    # tower but to one side"). tower_rooms moves it into the drum as a 2.6 m
    # newel cell and cuts the tower's rooms back to it; every key, kind,
    # name and owner stands, and it reverts itself if any door would be left
    # hanging on no wall.
    tower_rooms.absorb_stair_into_drum(
        d,
        [k for k in ("tower_lobby_0", "solar", "tower_chamber_2") if k in d.by_key],
        [k for k in ("stairs_tower_0", "stairs_tower_1", "stairs_tower_2") if k in d.by_key])

    # --- Massing ---
    top_z = max(r["z"] for r in d.rooms)
    storeys_max = top_z + 1
    range_h = 4.5 + 3.5 * storeys_max
    tower_h = range_h + 3.5

    # Family wing bounds for massing
    full_fam_shape = shape_of({"z": 0, **wing_strip.room_fields(0.0, -3.5, l_north, 3.5)})
    fb = full_fam_shape.bounds

    massing = [
        # Central Range: hip roof at tier 5, gable at tier 4
        {"kind": "range", "x1": x_cr_w, "y1": y_cr_s, "x2": x_cr_e, "y2": y_cr_n,
         "h": range_h, "roof": "hip" if tier == 5 else "gable"},
        # West South Wing
        {"kind": "range", "x1": round(x_cr_w - w_wing, 3), "y1": -l_south, "x2": x_cr_w, "y2": 0.0,
         "h": range_h, "roof": "gable"},
        # Gate Range
        {"kind": "range", "x1": x_gate_w, "y1": y_gate_s, "x2": x_g0, "y2": y_gate_n,
         "h": range_h, "roof": "gable"},
        {"kind": "range", "x1": x_g1, "y1": y_gate_s, "x2": x_gate_e, "y2": y_gate_n,
         "h": range_h, "roof": "gable"},
        # Family Wing (rotated)
        {"kind": "range", "x1": round(fb[0], 3), "y1": round(fb[1], 3),
         "x2": round(fb[2], 3), "y2": round(fb[3], 3),
         "h": range_h, "roof": "gable"},
        # Servants' Wing Ring
        {"kind": "range", "x1": x_svc_w, "y1": y_cr_n, "x2": x_cr_w, "y2": y_kc_s,
         "h": range_h, "roof": "gable"},
        {"kind": "range", "x1": x_svc_w, "y1": y_kc_n, "x2": x_cr_w, "y2": y_svc_n,
         "h": range_h, "roof": "gable"},
        {"kind": "range", "x1": x_svc_w, "y1": y_kc_s, "x2": x_kc_w, "y2": y_kc_n,
         "h": range_h, "roof": "gable"},
        {"kind": "range", "x1": x_kc_e, "y1": y_kc_s, "x2": x_cr_w, "y2": y_kc_n,
         "h": range_h, "roof": "gable"},
        # Octagonal Hinge Tower
        {"kind": "tower", "x1": round(cx_tower - apothem, 3), "y1": round(cy_tower - apothem, 3),
         "x2": round(cx_tower + apothem, 3), "y2": round(cy_tower + apothem, 3),
         "h": tower_h, "roof": "merlons", "shape": "cyl"},
        # Stair Tower on Face 90
        {"kind": "tower", "x1": stair_tower_rect[0], "y1": stair_tower_rect[1],
         "x2": stair_tower_rect[2], "y2": stair_tower_rect[3],
         "h": tower_h, "roof": "merlons", "shape": "box"},
    ]

    # Corner towers
    t_d = 4.0
    if style["tower_shape"] == "round":
        drum_apothem = round(spread(rng.uniform(0.7, 0.9), 0.7, 0.9, TOWER_APOTHEM), 2)
        _, _, bbox_sw = corner_drum([round(x_cr_w - w_wing, 3), y_gate_s,
                                     round(x_cr_w - w_wing + t_d, 3), round(y_gate_s + t_d, 3)], "SW", drum_apothem)
        _, _, bbox_se = corner_drum([round(x_cr_e - t_d, 3), y_gate_s,
                                     x_cr_e, round(y_gate_s + t_d, 3)], "SE", drum_apothem)
        _, _, bbox_nw = corner_drum([x_svc_w, round(y_svc_n - t_d, 3),
                                     round(x_svc_w + t_d, 3), y_svc_n], "NW", drum_apothem)
        massing.append({"kind": "tower", "x1": bbox_sw[0], "y1": bbox_sw[1],
                        "x2": bbox_sw[2], "y2": bbox_sw[3],
                        "h": tower_h, "roof": "merlons", "shape": "cyl"})
        massing.append({"kind": "tower", "x1": bbox_se[0], "y1": bbox_se[1],
                        "x2": bbox_se[2], "y2": bbox_se[3],
                        "h": tower_h, "roof": "merlons", "shape": "cyl"})
        massing.append({"kind": "tower", "x1": bbox_nw[0], "y1": bbox_nw[1],
                        "x2": bbox_nw[2], "y2": bbox_nw[3],
                        "h": tower_h, "roof": "merlons", "shape": "cyl"})
    else:
        massing.append({"kind": "tower", "x1": round(x_cr_w - w_wing, 3), "y1": y_gate_s,
                        "x2": round(x_cr_w - w_wing + t_d, 3), "y2": round(y_gate_s + t_d, 3),
                        "h": tower_h, "roof": "merlons", "shape": "box"})
        massing.append({"kind": "tower", "x1": round(x_cr_e - t_d, 3), "y1": y_gate_s,
                        "x2": x_cr_e, "y2": round(y_gate_s + t_d, 3),
                        "h": tower_h, "roof": "merlons", "shape": "box"})
        massing.append({"kind": "tower", "x1": x_svc_w, "y1": round(y_svc_n - t_d, 3),
                        "x2": round(x_svc_w + t_d, 3), "y2": y_svc_n,
                        "h": tower_h, "roof": "merlons", "shape": "box"})

    # Gate box over gate passage
    massing.append({"kind": "gate", "x1": x_g0, "y1": round(y_gate_s - 0.8, 3), "x2": x_g1, "y2": y_gate_n,
                    "h": range_h + 1.5, "roof": "merlons"})

    # Flip horizontally if family wing is on West
    if family_wing_side == "W":
        for r in d.rooms:
            r["rect"] = [round(-r["rect"][2], 3), r["rect"][1], round(-r["rect"][0], 3), r["rect"][3]]
            if r.get("pivot"):
                r["pivot"] = [round(-float(r["pivot"][0]), 3), float(r["pivot"][1])]
            if r.get("yaw"):
                r["yaw"] = -float(r["yaw"])
            if r.get("poly"):
                r["poly"] = [[round(-float(x), 3), float(y)] for x, y in r["poly"]]
        for dd in d.doors:
            dd["x"] = round(-dd["x"], 3)
        for c in courts:
            c[0], c[2] = round(-c[2], 3), round(-c[0], 3)
        for m in massing:
            m["x1"], m["x2"] = round(-m["x2"], 3), round(-m["x1"], 3)

    # Overall bounds
    all_bounds = [list(shape_of(r).bounds) if has_shape(r) else r["rect"] for r in d.rooms]
    min_x = min(b[0] for b in all_bounds)
    max_x = max(b[2] for b in all_bounds)
    min_y = min(b[1] for b in all_bounds)
    max_y = max(b[3] for b in all_bounds)
    total_w = max_x - min_x
    total_l = max_y - min_y

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": tier,
        "archetype": "palace",
        "storeys": storeys_max,
        "width": round(total_w, 3),
        "length": round(total_l, 3),
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],
        "style": style,
        "massing": massing,
        "courts": courts,
        "rooms": d.rooms,
        "doors": d.doors,
        "stairs": d.stairs,
        "entrance": {"room": "gate_passage", "x": 0.0, "y": round(y_gate_s, 3)},
        "_mirror": mirror,
        "_waives": sorted(waives),
    }
