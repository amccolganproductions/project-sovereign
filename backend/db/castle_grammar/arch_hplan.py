"""Archetype E — the H-plan (tier 3; Vanbrugh's shape).

A grand symmetrical country-house plan:
- A CENTRAL BLOCK running east-west (7 m deep, 38 m long).
- A WEST WING running north-south (8.5-9.5 m wide, 34-40 m long) projecting both
  south and north of the central block (service wing).
- An OCTAGONAL HINGE TOWER where the family wing leaves the central block;
  the block's end wall is flush with the tower's face at 180 degrees.
- An ANGLED FAMILY WING (7 m deep, capped at 22 m) leaving the hinge tower at 20-60 degrees off
  the block's axis (the SIDE is a roll, north or south; HOW FAR is a weighted
  crc spread peaking near 45, taken up by a wedge ``wing_lobby_z``), its end
  wall flush with that face (apothem = wing_depth / (2 x tan(22.5 deg)) = 8.45 m).
  The wing's court side faces the forecourt.
- A GATE COURT ("Courtyard") between the wings' south arms, closed on the south
  by a GATE BLOCK between the wing tips holding gate_passage (the ENTRANCE on
  the plan's south-most edge), porter_lodge, guard_room, gaol (locked gate door
  dc 15) and barracks (garrison bunks).
- Between the wings' north arms: a pleasance (open-air garden court) or a
  kitchen court ("Service Court") ringed by a low z0 service range.
- CENTRAL BLOCK z0: the GREAT HALL (>= 150 m^2) and a Great Parlour; a screens
  passage at the hall's service end; the BUTTERY (south) and PANTRY (north) beside
  the screens passage; the SERVERY between screens and KITCHEN; the KITCHEN at z0
  doored to the servery; and a stacked service stair to the basement.
- CENTRAL BLOCK z1: the LONG GALLERY (whole length on south side, 3.5 m deep, one
  rect <= 40 m), antechambers, the COUNCIL HALL and the WAR ROOM over the hall end.
- BASEMENT z-1: Undercroft, Wine Cellar, and Servant Dormitories reached by the
  stacked service stair; also Larder when north court is a pleasance.
- HINGE TOWER: every storey is one octagon room:
  * z0: Tower Lobby (kind: antechamber), doored to Parlour and wing passage;
  * z1: the SOLAR (key solar) with its garderobe and wardrobe as small rect rooms
    attached to spare faces;
  * z2: Great Chamber (kind: great_chamber — a STATE room, not a bedroom);
  plus a stacked stair room attached flush to the north face (Face 90 deg).
- WINGS: bed-chamber suites off a wing PASSAGE (mural_passage) on each storey:
  each suite = a chamber off the wing passage (no closets; chamber takes the
  full width; family wing rooms 5.5-6.5 m wide). The CHAPEL at z0 in the family wing.
  Counting house in the service side. Storey preference 2 or 3 (at 3 the square wing
  carries z2 suites; family wing carries z2 suites on both 2 and 3 for chamber overflow).

ROLLS, in this order, off the single rng assemble seeds:
  1  mirror               p 0.50      consumed by assemble, never here
  2  block sizes          w_wing, l_south_base, l_north_base
  3  s_pref               2 | 2 | 3   storey preference (band (2, 3))
  4  north court kind     p 0.50      pleasance (basement stores), else kitchen_court
  5  chapel tip           p 0.50      unused placeholder roll to maintain seed stream
  6  optional rooms       weights     sorted keys, one draw each
  7  style                tint, moat, tower shape, quirks, faith
  8  wing angle           -45.0 or 45.0: WHICH SIDE the family wing leaves by
                          (how far off the tower's face is a crc, 20-60 deg)

WAIVES: battlements waived (an H-plan is a grand country house, not a fortress).
"""
from __future__ import annotations

import math
import random
from typing import Any

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from . import tower_rooms
from .geometry import corner_drum, face_span, hinge_tower

# --- THE HINGE ANGLE --------------------------------------------------------
# The family wing left the octagon at exactly 45 degrees on every seed,
# because an octagon's faces lie every 45 degrees and the wing's end wall had
# to be flush against one. The user, shown the sheet: the hinge angle should
# vary. It does now, on a weighted crc spread from a shallow twenty to a hard
# sixty, peaking near the forty-five it used to be — and what takes up the
# difference is a WEDGE LOBBY between the tower's own face and the wing's end
# wall, so both ends of it still have a straight span of their own to door
# across. A crc, never a draw: the draw count is law.
WING_DEG_KNOTS = ((0.00, 20.0), (0.20, 34.0), (0.45, 42.0), (0.60, 46.0),
                  (0.82, 53.0), (1.00, 60.0))


def _hinge_deg(seed, tag: str = "hplan") -> float:
    """The angle the wing leaves the hinge tower at, snapped to a 12-gon face (30 or 60 deg)."""
    import zlib

    from .strips import weighted
    t = ((zlib.crc32(f"{seed}:hinge:{tag}".encode()) & 0xFFFFFFFF) % 1000) / 999.0
    deg = weighted(t, WING_DEG_KNOTS)
    return 30.0 if deg < 45.0 else 60.0
from .strips import (
    ASPECT_MIN,
    GRAMMAR_MIN_W,
    RANGE_DEPTH,
    SMALL_MIN_W,
    TOWER_APOTHEM,
    Strip,
    slice_run,
    spread,
    state_area,
    widen,
)

BAND = (2, 3)
# No bedroom on an H-plan is bigger than this, so the floor rule (a state
# room is never under 1.4 of the largest lodging) is a fixed 84 m^2 and the
# tier table decides the rest.
LODGING_CAP = 60.0

DEFAULT_OPTIONAL = {
    "still_room": 0.5, "dairy": 0.5, "bakehouse": 0.5, "brewhouse": 0.5,
    "servants_hall": 0.6, "steward_room": 0.5, "study": 0.4,
    "withdrawing_chamber": 0.5, "treasury": 0.4, "oratory": 0.4,
}

WAIVES = ("battlements",)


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
    """Solve an H-plan castle layout in local coordinates.
    Assemble finishes it: mirrors if _mirror, centres bbox on origin, and
    stamps windows/outer from geometry."""
    from db.castle_plan import (GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
                                _Draft, _chamber_name, _chamber_reqs, _first_name,
                                _room_role)

    tier = int(manifest["tier"])
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    family = [c for c in chambers if c["kind"] == "canopy_chamber"]
    lodgings = [c for c in chambers if c["kind"] == "lodging_chamber"]
    guests = [c for c in chambers if c["kind"] == "guest_chamber"]
    others = [c for c in chambers if c["kind"] not in
              ("officer_chamber", "canopy_chamber", "lodging_chamber", "guest_chamber")]
    dorms = list(dorms)
    if not dorms:
        dorms = [{"kind": "servant_dorm", "label": "Servants' Dormitory",
                  "owners": [], "beds": [["Cot", 4]], "near": "kitchen", "z": None}]

    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = max(2, (len(garrison) + 1) // 2)

    # 1. mirror (consumed by assemble, never here)
    mirror = rng.random() < 0.5

    # 2. block sizes
    # THE H-PLAN TAKES THE STATE TABLE. Every room of the central block was
    # laid on hardcoded coordinates, so its hall was 150 m^2 whatever the
    # tier while the tower over it held a 193 m^2 "guest chamber" — the floor
    # rule (a state room is never under 1.4 of the largest bedroom) was broken
    # at both ends. The block is now as deep as a hall of the tier's own area
    # wants, the hall's run comes off strips.STATE_ROOM_AREA, and the block
    # grows EASTWARD for it: the service suite at its west end keeps the
    # coordinates it was laid on.
    d_cb = 9.0
    hall_area = state_area("great_hall", tier, LODGING_CAP)
    hall_w = round(max(21.5, hall_area / d_cb), 2)
    parlour_w = round(max(4.5, ASPECT_MIN * d_cb + 0.1), 2)
    l_cb = round(9.5 + 2.5 + hall_w + parlour_w, 2)
    # WEIGHTED SIZES: the same three draws, re-mapped. The west wing's depth
    # was a metre of variety for the whole realm; it is now the grammar's
    # range-depth spread (6.4-9.0, peak 7.4), and the two arms' lengths are
    # stretched to +/- 30 % with the long tail toward long, so an H-plan can
    # be a stubby one or a long-armed one and most are neither.
    w_wing = round(spread(rng.uniform(8.5, 9.5), 8.5, 9.5, RANGE_DEPTH), 2)
    l_south_base = round(widen(rng.uniform(16.0, 19.0), 16.0, 19.0), 2)
    l_north_base = round(widen(rng.uniform(14.0, 17.0), 14.0, 17.0), 2)

    # 3. s_pref
    s_pref = rng.choice((2, 2, 3))
    if tier <= 2:
        s_pref = 2      # (PLAN_CT2 P1) the draw is made; a Count's household still stays on two storeys

    # 4. north court kind: True = pleasance, False = kitchen_court
    want_pleasance = rng.random() < 0.5

    # 5. chapel tip roll (kept for RNG stream compatibility)
    _ = rng.random() < 0.5

    # 6. optional rooms
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights[k] for k in sorted(weights)}

    # 7. style
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.35,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    # 8. wing angle (-45.0 or 45.0 degrees)
    wing_angle = rng.choice((-45.0, 45.0))

    storeys_w = s_pref
    storeys_e = 3
    storeys_tower = 3

    # Wing growth to house all chamber suites (the storey trade)
    # The angled family wing is capped at 22 m; overflow is housed on its z2,
    # and if still short in the square wing / block, never by lengthening the arm.
    all_chambers = family + officers + lodgings + guests + others
    n_chambers = len(all_chambers)
    req_run = sum(CHAMBER_PREF_W.get(c["kind"], 4.0) for c in all_chambers)
    l_south = l_south_base
    l_north = l_north_base
    l_wing = 22.0
    if s_pref == 2 and (n_chambers > 10 or req_run > 45.0):
        extra = max(n_chambers - 10, (req_run - 45.0) / 4.0) * 1.5
        l_south = min(22.0, l_south + extra * 0.5)
        l_north = min(20.0, l_north + extra * 0.5)

    # Main block bounds
    x_cb_w = -19.0                              # the service end never moves
    x_hall_0 = -7.0                             # nor does the screens passage
    x_hall_1 = round(x_hall_0 + hall_w, 2)
    x_cb_e = round(x_hall_1 + parlour_w, 2)     # the parlour closes the block
    y_cb_s = -d_cb / 2.0
    y_cb_n = d_cb / 2.0

    # West wing bounds (square / straight service wing)
    y_wing_s = y_cb_s - l_south
    y_wing_n = y_cb_n + l_north
    x_ww_w = x_cb_w - w_wing
    x_ww_e = x_cb_w

    w_pass = 2.2
    wing_depth = 7.0
    half_depth = wing_depth / 2.0

    # 12-gon hinge tower geometry (apothem = 9.0 m, 18 m across, faces every 30 deg)
    apothem = 9.0
    cx = round(x_cb_e + apothem, 3)
    cy = 0.0
    poly_tower, rect_tower = hinge_tower(cx, cy, apothem, sides=12)

    # Tower attached rooms: stacked stair room on Face 90 (North),
    # garderobe on Face 0 (East), wardrobe on Face 270 (South).
    # Narrowed / shifted in x and y to clear the wing at 60 / 300 / 30 / 330 deg.
    stair_tower_rect = [round(cx - 2.4, 3), round(cy + apothem, 3),
                        round(cx + 1.2, 3), round(cy + apothem + 4.0, 3)]
    gard_rect = [round(cx + apothem, 3), round(cy - 1.3, 3),
                 round(cx + apothem + 2.5, 3), round(cy + 1.3, 3)]
    ward_rect = [round(cx - 2.4, 3), round(cy - apothem - 3.0, 3),
                 round(cx + 1.2, 3), round(cy - apothem, 3)]

    # Strip for rotated family wing (East wing). The SIDE is the rng's draw;
    # the angle is snapped to the nearest 12-gon face (30, 60 deg).
    hinge_deg = _hinge_deg(seed)
    wing_face = (360.0 - hinge_deg) if wing_angle == -45.0 else hinge_deg
    style["hinge_deg"] = hinge_deg
    th = math.radians(wing_face)
    cos_a, sin_a = round(math.cos(th), 4), round(math.sin(th), 4)
    span_wing = face_span(cx, cy, apothem, 12, wing_face)
    mx = round((span_wing[0][0] + span_wing[1][0]) / 2.0, 3)
    my = round((span_wing[0][1] + span_wing[1][1]) / 2.0, 3)
    strip_e = Strip(key="wing_e", origin=(mx, my),
                    axis=(cos_a, sin_a),
                    depth=wing_depth, run=(0.0, l_wing))

    if wing_angle == -45.0:
        # v=-half is court side (forecourt)
        pv0, pv1 = -half_depth, -half_depth + w_pass
        cv0, cv1 = -half_depth + w_pass, half_depth
    else:
        # v=+half is court side (north court)
        pv0, pv1 = half_depth - w_pass, half_depth
        cv0, cv1 = -half_depth, half_depth - w_pass

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    # --- Courts ---
    d_gate = 5.5
    y_gate_n = y_wing_s + d_gate
    x_court_e = x_cb_e
    x_ncourt_e = x_cb_e

    court_rect = [x_cb_w, y_gate_n, x_court_e, y_cb_s]
    d.room("courtyard", "Courtyard", 0, court_rect, "courtyard", windows="none")
    courts = [court_rect]

    if want_pleasance:
        north_court_rect = [x_cb_w, y_cb_n, x_ncourt_e, y_wing_n]
        d.room("pleasance", "Pleasance", 0, north_court_rect, "pleasance", windows="none")
        courts.append(north_court_rect)
    else:
        d_svc = 5.5
        y_svc_s = y_wing_n - d_svc
        north_court_rect = [x_cb_w, y_cb_n, x_ncourt_e, y_svc_s]
        d.room("kitchen_court", "Service Court", 0, north_court_rect, "kitchen_court", windows="none")
        courts.append(north_court_rect)

    # --- Gate Block z0 ---
    x_east = x_court_e
    x_g0 = -2.0
    x_g1 = 2.0
    d.room("gate_passage", "Gate Passage", 0, [x_g0, y_wing_s, x_g1, y_gate_n], "gate_passage")
    d.room("guard_room", "Guard Room", 0, [-10.0, y_wing_s, x_g0, y_gate_n], "guard_room",
           beds=[("Bunk Bed", min(bunks, 4))], owners=garrison[:8], privacy=1)
    d.room("gaol", "Gaol", 0, [x_cb_w, y_wing_s, -10.0, y_gate_n], "gaol", privacy=2)
    porter_w = 3.2
    d.room("porter_lodge", "Porter's Lodge", 0, [x_g1, y_wing_s, x_g1 + porter_w, y_gate_n], "porter_lodge")
    d.room("barracks", "Garrison Barracks", 0, [x_g1 + porter_w, y_wing_s, x_east, y_gate_n], "barracks",
           beds=[("Bunk Bed", bunks)], owners=garrison[8:], privacy=1)

    d.door("gate_passage", "courtyard")
    d.door("gate_passage", "guard_room")
    d.door("gate_passage", "porter_lodge")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
    d.door("guard_room", "courtyard")
    d.door("porter_lodge", "courtyard")
    d.door("barracks", "courtyard")

    # --- Central Block z0 ---
    # Service Suite: Service Stairs & Pantry (S), Kitchen & Servery (N) [-19.0, -9.5]
    stair_svc_rect = [-19.0, y_cb_s, -16.5, 0.0]
    d.room("stairs_svc_0", "Service Stairs", 0, stair_svc_rect, "stairs")
    d.room("pantry", "Pantry", 0, [-16.5, y_cb_s, -13.5, 0.0], "pantry")
    d.room("buttery", "Buttery", 0, [-13.5, y_cb_s, -9.5, 0.0], "buttery")

    d.room("kitchen", "Kitchen", 0, [-19.0, 0.0, -14.0, y_cb_n], "kitchen")
    d.room("servery", "Servery", 0, [-14.0, 0.0, -9.5, y_cb_n], "servery")

    # Screens Passage [-9.5, -7.0]
    d.room("screens", "Screens Passage", 0, [-9.5, y_cb_s, x_hall_0, y_cb_n], "mural_passage")

    # Great Hall: the tier's own area off strips.STATE_ROOM_AREA
    d.room("great_hall", "Great Hall", 0, [x_hall_0, y_cb_s, x_hall_1, y_cb_n], "great_hall", fancy=2)

    # Great Parlour (4.5 m of the block's east end)
    d.room("parlour", "Great Parlour", 0, [x_hall_1, y_cb_s, x_cb_e, y_cb_n], "parlour", fancy=1)

    # Central Block z0 doors (Kitchen Law: all within 3 hops of Great Hall)
    d.door("screens", "courtyard")
    d.door("screens", "great_hall")
    d.door("screens", "buttery")
    d.door("screens", "servery")
    d.door("buttery", "pantry")
    d.door("servery", "kitchen")
    d.door("kitchen", "stairs_svc_0")

    d.door("great_hall", "parlour")
    d.door("parlour", "courtyard")
    if want_pleasance:
        d.door("great_hall", "pleasance")
    else:
        d.door("great_hall", "kitchen_court")
        d.door("kitchen", "kitchen_court")

    # --- Central Block z1 ---
    # Long Gallery across the whole south frontage (<= 40 m)
    gal_d = 3.0
    y_st = round(y_cb_s + gal_d, 3)
    d_st = round(y_cb_n - y_st, 3)
    d.room("long_gallery", "Long Gallery", 1, [-19.0, y_cb_s, x_cb_e, y_st], "long_gallery", fancy=2)
    # State rooms over the north band, each the tier table's own area
    w_war = round(max(GRAMMAR_MIN_W, state_area("war_room", tier, LODGING_CAP) / d_st), 2)
    w_cncl = round(max(GRAMMAR_MIN_W, state_area("council", tier, LODGING_CAP) / d_st), 2)
    x_war1 = round(-19.0 + w_war, 2)
    x_cncl1 = round(x_war1 + w_cncl, 2)
    x_ante = round(x_cncl1 + max(GRAMMAR_MIN_W, (x_cb_e - x_cncl1) / 2.0), 2)
    d.room("war_room", "War Room", 1, [-19.0, y_st, x_war1, y_cb_n], "war_room", privacy=2)
    d.room("council", "The Council Hall", 1, [x_war1, y_st, x_cncl1, y_cb_n], "council", fancy=2)
    d.room("antechamber_w", "West Antechamber", 1, [x_cncl1, y_st, x_ante, y_cb_n], "antechamber")
    d.room("antechamber_e", "East Antechamber", 1, [x_ante, y_st, x_cb_e, y_cb_n], "antechamber")

    d.door("long_gallery", "antechamber_w")
    d.door("long_gallery", "antechamber_e")
    d.door("antechamber_w", "council")
    d.door("council", "war_room")

    # --- Basement z -1 under Central Block ---
    d.room("stairs_svc_-1", "Service Stairs", -1, stair_svc_rect, "stairs")
    d.stairs.append(["stairs_svc_-1", "stairs_svc_0"])

    total_dorm_owners = [o for d_req in dorms for o in d_req.get("owners", [])]

    if want_pleasance:
        d.room("larder", "Larder", -1, [-16.5, 0.0, -9.0, y_cb_n], "larder")
        d.room("undercroft", "Undercroft", -1, [-16.5, y_cb_s, 2.0, 0.0], "undercroft")
        d.room("wine_cellar", "Wine Cellar", -1, [-9.0, 0.0, 2.0, y_cb_n], "wine_cellar")
        d.room("dorm_0", "Servants' Dormitory", -1, [2.0, y_cb_s, x_cb_e, y_cb_n], "servant_dorm",
               beds=[("Cot", max(4, len(total_dorm_owners)))], owners=total_dorm_owners)

        d.door("stairs_svc_-1", "undercroft")
        d.door("undercroft", "larder")
        d.door("undercroft", "wine_cellar")
        d.door("wine_cellar", "dorm_0")
    else:
        d.room("undercroft", "Undercroft", -1, [-16.5, y_cb_s, 2.0, y_cb_n], "undercroft")
        d.room("wine_cellar", "Wine Cellar", -1, [2.0, y_cb_s, 8.0, y_cb_n], "wine_cellar")
        d.room("dorm_0", "Servants' Dormitory", -1, [8.0, y_cb_s, x_cb_e, y_cb_n], "servant_dorm",
               beds=[("Cot", max(4, len(total_dorm_owners)))], owners=total_dorm_owners)

        d.door("stairs_svc_-1", "undercroft")
        d.door("undercroft", "wine_cellar")
        d.door("wine_cellar", "dorm_0")

        # z0 North service range (beyond the kitchen)
        x_end = min(x_cb_e, x_ncourt_e)
        svc_rooms = [("larder", "Larder", "larder", 4.0)]
        if opt.get("still_room"):
            svc_rooms.append(("still_room", "Still Room", "still_room", 3.5))
        if opt.get("dairy"):
            svc_rooms.append(("dairy", "Dairy", "dairy", 3.5))
        if opt.get("bakehouse"):
            svc_rooms.append(("bakehouse", "Bakehouse", "bakehouse", 4.0))
        if opt.get("brewhouse"):
            svc_rooms.append(("brewhouse", "Brewhouse", "brewhouse", 4.0))
        if opt.get("servants_hall"):
            svc_rooms.append(("servants_hall", "Servants' Hall", "servants_hall", 5.0))

        items = list(svc_rooms)
        spans = slice_run((x_cb_w, x_end), [r[3] for r in items], min_w=SMALL_MIN_W)
        while spans is None and len(items) > 1:
            items.pop()
            spans = slice_run((x_cb_w, x_end), [r[3] for r in items], min_w=SMALL_MIN_W)
        if spans is not None:
            for (key, name, kind, _), (u0, u1) in zip(items, spans):
                d.room(key, name, 0, [u0, y_svc_s, u1, y_wing_n], kind)
                d.door(key, "kitchen_court")

    # --- Hinge Tower ---
    # Stacked tower stair on Face 90 (North)
    for z in range(storeys_tower):
        d.room(f"stairs_tower_{z}", "Tower Stairs", z, stair_tower_rect, "stairs")
        if z > 0:
            d.stairs.append([f"stairs_tower_{z-1}", f"stairs_tower_{z}"])

    # z0 Tower Lobby (antechamber)
    d.room("tower_lobby", "Tower Lobby", 0, rect_tower, "antechamber")["poly"] = poly_tower
    d.door("parlour", "tower_lobby")
    d.door("tower_lobby", "stairs_tower_0")

    # z1 Solar suite
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    d.room("solar", solar_name, 1, rect_tower, "family_chamber",
           beds=lord_beds, owners=lord_owners, cradles=lord_cradles,
           privacy=3, fancy=2)["poly"] = poly_tower
    d.room("garderobe", "Garderobe", 1, gard_rect, "garderobe")
    d.room("wardrobe", "Wardrobe", 1, ward_rect, "wardrobe")

    d.door("long_gallery", "solar")
    d.door("antechamber_e", "solar")
    d.door("solar", "stairs_tower_1")
    d.door("solar", "garderobe")
    d.door("solar", "wardrobe")

    # z2 Great Chamber (if storeys_tower >= 3)
    if storeys_tower >= 3:
        # THE GREAT CHAMBER IS A STATE ROOM, not a bedroom. Kinded a guest
        # chamber it was a 193 m^2 lodging, and the floor rule then wanted a
        # 270 m^2 hall to stand over it.
        d.room("great_chamber", "Great Chamber", 2, rect_tower, "great_chamber",
               fancy=2, privacy=2)["poly"] = poly_tower
        d.door("great_chamber", "stairs_tower_2")

    # --- West Wing (Square Service Wing) ---
    stair_bw_rect = [x_ww_e - w_pass, y_wing_n - 2.6, x_ww_e, y_wing_n]
    pass_y0 = y_wing_s
    pass_y1 = y_wing_n - 2.6
    pass_w_rect = [x_ww_e - w_pass, pass_y0, x_ww_e, pass_y1]

    for z in range(storeys_w):
        d.room(f"stairs_back_w_{z}", "West Back Stairs", z, stair_bw_rect, "stairs")
        d.room(f"passage_w_{z}", "West Gallery" if z > 0 else "West Passage", z, pass_w_rect, "mural_passage")
        d.door(f"passage_w_{z}", f"stairs_back_w_{z}")
        if z > 0:
            d.stairs.append([f"stairs_back_w_{z-1}", f"stairs_back_w_{z}"])

        if z == 0:
            d.door("passage_w_0", "courtyard")
            # LOCKED (bugs-1129c): an open back door let every prisoner of
            # an H-plan gaol walk out by the passage (shut_in never held).
            # Kind stays a plain door: cells.carve finds the entry by "gate".
            d.door("gaol", "passage_w_0", locked=True, dc=15)
            d.door("kitchen", "passage_w_0")
            d.door("stairs_svc_0", "passage_w_0")
            if not want_pleasance:
                d.door("passage_w_0", "kitchen_court")
        elif z == 1:
            d.door("long_gallery", "passage_w_1")
            d.door("war_room", "passage_w_1")

    # Counting House in service side (West Wing)
    d.room("counting", "Counting House", 0, [x_ww_w, y_wing_s, x_ww_e - w_pass, y_wing_s + 4.0], "counting")
    d.door("counting", "passage_w_0")

    # --- East Wing (Angled Family Wing leaving Hinge Tower) ---
    u_stair = round(l_wing - 3.0, 3)
    for z in range(storeys_e):
        stair_f = strip_e.room_fields(u_stair, pv0, l_wing, pv1)
        d.room(f"stairs_back_e_{z}", "East Back Stairs", z, stair_f["rect"], "stairs").update(stair_f)
        if z > 0:
            d.stairs.append([f"stairs_back_e_{z-1}", f"stairs_back_e_{z}"])

        pass_f = strip_e.room_fields(0.0, pv0, u_stair, pv1)
        d.room(f"passage_e_{z}", "East Gallery" if z > 0 else "East Passage", z, pass_f["rect"], "mural_passage").update(pass_f)
        d.door(f"passage_e_{z}", f"stairs_back_e_{z}")

        if z == 0:
            d.door("tower_lobby", "passage_e_0")
        elif z == 1:
            d.door("solar", "passage_e_1")
        elif z == 2:
            d.door("great_chamber", "passage_e_2")

    # Chapel in East Wing at z0, its run off the tier table's own area
    u_chap_len = round(min(13.0, max(7.0, state_area("chapel", tier, LODGING_CAP)
                                     / max(cv1 - cv0, 0.1))), 2)
    chap_f = strip_e.room_fields(0.0, cv0, u_chap_len, cv1)
    d.room("chapel", "Chapel", 0, chap_f["rect"], "chapel", fancy=1).update(chap_f)
    d.door("chapel", "passage_e_0")

    # --- Chamber suites in outer wing strips ---
    # Nobles sleep upstairs: z1 East (family wing), then z2 East (wing overflow),
    # then z1 West (square wing), z2 West (if 3 storeys), then ground floor.
    strips_to_slice = []
    # z1 East (u from 0 to u_stair)
    strips_to_slice.append((1, "e", 0.0, u_stair))
    # z2 East (u from 0 to u_stair)
    if storeys_e >= 3:
        strips_to_slice.append((2, "e", 0.0, u_stair))
    # z1 West
    strips_to_slice.append((1, "w", y_wing_s, pass_y1))
    # z2 West
    if storeys_w >= 3:
        strips_to_slice.append((2, "w", y_wing_s, pass_y1))
    # z0 East (after chapel)
    strips_to_slice.append((0, "e", u_chap_len, u_stair))
    # z0 West (after counting house)
    strips_to_slice.append((0, "w", y_wing_s + 4.0, pass_y1))

    req_queue = list(all_chambers)
    suite_idx = 0
    spilled_owners = []

    for z, wing, ya, yb in strips_to_slice:
        pass_key = f"passage_{wing}_{z}"
        total_l = yb - ya
        if total_l < GRAMMAR_MIN_W:
            continue

        if wing == "e":
            w_base = 5.5
        else:
            rx0, rx1 = x_ww_w, x_ww_e - w_pass
            w_base = max(4.0, round(0.56 * (rx1 - rx0), 2))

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
        if not strip_items and n_guest == 0 and total_l >= w_base:
            n_guest = 1
        for _ in range(n_guest):
            wants.append(w_base)
            strip_items.append(None)

        spans = slice_run((ya, yb), wants, min_w=w_base)
        if not spans:
            continue

        for (u0, u1), req in zip(spans, strip_items):
            ch_key = f"suite_ch_{suite_idx}"
            suite_idx += 1

            if req:
                name = _chamber_name(req, names, themes, theme_i)
                kind = _room_role(req["kind"])
                beds = [tuple(b) for b in req.get("beds", [["Bed", 1]])]
                owners = list(req.get("owners", []))
                cradles = int(req.get("cradles", 0) or 0)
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

            if wing == "e":
                ch_f = strip_e.room_fields(u0, cv0, u1, cv1)
                d.room(ch_key, name, z, ch_f["rect"], kind,
                       beds=beds, owners=owners, cradles=cradles,
                       privacy=privacy, fancy=fancy, reserved=reserved).update(ch_f)
            else:
                rx0, rx1 = x_ww_w, x_ww_e - w_pass
                d.room(ch_key, name, z, [rx0, u0, rx1, u1], kind,
                       beds=beds, owners=owners, cradles=cradles,
                       privacy=privacy, fancy=fancy, reserved=reserved)

            d.door(ch_key, pass_key)

    for req in req_queue:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req.get("owners", []))

    # --- Pallets & Spill ---
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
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
        [k for k in ("tower_lobby", "solar", "great_chamber") if k in d.by_key],
        [k for k in ("stairs_tower_0", "stairs_tower_1", "stairs_tower_2") if k in d.by_key])

    # --- Massing ---
    top_z = max(r["z"] for r in d.rooms)
    storeys_max = top_z + 1
    range_h = 4.5 + 3.5 * storeys_max

    massing = [
        {"kind": "range", "x1": x_cb_w, "y1": y_cb_s, "x2": x_cb_e, "y2": y_cb_n,
         "h": range_h, "roof": "gable"},
        {"kind": "range", "x1": x_ww_w, "y1": y_wing_s, "x2": x_cb_w, "y2": y_wing_n,
         "h": range_h, "roof": "gable"},
    ]

    # Rotated wing bounding box for massing range
    from .geometry import bbox, shape_of
    wing_rooms = [r for r in d.rooms if r.get("key", "").startswith("suite_ch_") and r.get("yaw") or
                  r.get("key", "").startswith("stairs_back_e") or r.get("key") == "chapel" or
                  r.get("key", "").startswith("passage_e")]
    if wing_rooms:
        wing_bb = bbox(shape_of(r).bounds for r in wing_rooms)
        if wing_bb:
            massing.append({"kind": "range", "x1": round(wing_bb[0], 3), "y1": round(wing_bb[1], 3),
                            "x2": round(wing_bb[2], 3), "y2": round(wing_bb[3], 3),
                            "h": range_h, "roof": "gable"})

    # Hinge Tower massing
    massing.append({"kind": "tower", "x1": round(cx - apothem, 3), "y1": round(cy - apothem, 3),
                    "x2": round(cx + apothem, 3), "y2": round(cy + apothem, 3),
                    "h": range_h + 3.5, "roof": "merlons", "shape": "cyl"})

    # Corner towers on West Wing
    t_d = 4.0
    is_round = (style["tower_shape"] == "round")
    t_shape = "cyl" if is_round else "box"
    sq_nw = [x_ww_w, y_wing_n - t_d, x_ww_w + t_d, y_wing_n]
    sq_sw = [x_ww_w, y_wing_s, x_ww_w + t_d, y_wing_s + t_d]

    if is_round:
        # the corner drums keep their one draw and get the grammar's tower
        # spread: 3.2 m in the main, 2.6 for a slim one, 4.4 for a fat one
        drum_apothem = round(spread(rng.uniform(0.7, 0.9), 0.7, 0.9, TOWER_APOTHEM), 2)
        _, _, bbox_nw = corner_drum(sq_nw, "NW", drum_apothem)
        _, _, bbox_sw = corner_drum(sq_sw, "SW", drum_apothem)
        towers = [bbox_nw, bbox_sw]
    else:
        towers = [sq_nw, sq_sw]

    for (tx1, ty1, tx2, ty2) in towers:
        massing.append({"kind": "tower", "x1": tx1, "y1": ty1, "x2": tx2, "y2": ty2,
                        "h": range_h + 3.5, "roof": "merlons", "shape": t_shape})

    massing.append({"kind": "gate", "x1": x_g0, "y1": y_wing_s - 1.0, "x2": x_g1, "y2": y_gate_n,
                    "h": range_h + 1.5, "roof": "merlons"})

    if not want_pleasance:
        massing.append({"kind": "range", "x1": x_cb_w, "y1": y_wing_n - 5.5, "x2": x_cb_e, "y2": y_wing_n,
                        "h": 5.5, "roof": "gable"})

    total_w = cx + apothem - x_ww_w
    total_l = y_wing_n - y_wing_s

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": 3,
        "archetype": "h_plan",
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
        "entrance": {"room": "gate_passage", "x": 0.0, "y": round(y_wing_s, 3)},
        "_mirror": mirror,
        "_waives": sorted(WAIVES),
    }
