"""Archetype long_house (tiers 2 and 3).

Strawberry Hill: a long thin ASYMMETRIC house.
- A SQUARE BLOCK at the near (south) end holding Great Hall (>= 150 m^2) over an
  undercroft (z -1) with wine cellar, gaol, guard room, and stacked stair; screens
  passage between hall and spine with the entrance portal on the south wall.
- Over the hall block on z1: the Solar over the near half and the Council Hall over the other half.
- A long thin SPINE running north: gallery 3.0 m wide on z0 ("The Long Passage") and
  4.0 m wide on z1 ("Long Gallery").
- Rooms hang off ONE side of the spine for the first 60% of its length (single-banked),
  and off BOTH sides for the far 40% (double-banked).
- 1 to 3 poly bay windows ("First Bay", "Second Bay", "Third Bay") on z1 hanging off
  the outer walls of chambers.
- A 90-degree SERVICE WING (8-14 m long) next to the hall block on wing_side: servery
  lobby opens off spine's first bay, kitchen, buttery and pantry open directly off the
  lobby (3 hops from hall: hall -> screens -> lobby -> kitchen). Larder beyond kitchen.
- At the far (north) end: a 12-sided ROUND DRUM tower (apothem ~3.3 m) holding
  Round Chamber (great_chamber) on z1 and Chapel on z0, with a stacked 2.6 x 2.6 rect
  stair cell abutting the drum inside the last spine bay.

OFF CRC32 OF THE SEED, never a roll (so no draw below moves): the drum's
apothem (2.8-4.55, a 5.6-9 m tower), a SECOND TOWER on the hall block's far
corner at p 0.4 (round or square), an L-SHAPED SPINE at p 0.3 (the far third
turns ninety degrees at an octagonal hinge and runs away from the service
wing, and the arm is banked on both sides), the bays' span (3.0-4.5 m) and a
fourth bay at p 0.4, the double-banked fraction of a straight spine
(30-60 %), and the service wing's length (9.6-18 m).

ROLLS (in fixed order off the single rng):
  1  s_pref       2 | 3              storey preference
  2  mirror       p 0.50             consumed by assemble, never here
  3  spine_len    36.0 - 56.0 m      length of the long spine
  4  block_depth  12.0 - 14.0 m      depth of the square hall block
  5  bay_count    1 - 3              number of state bay windows on z1
  6  wing_side    -1 | +1            side of spine for service wing (-1=West, +1=East)
  7  opt_rooms    weights            optional room draws
  8  style        style dict         tint, moat, tower_shape, quirks, faith

WAIVES:
  - courtyard: a long house is an asymmetric linear villa, not built around a court.
  - gate_passage: entrance is a direct portal into the screens passage; no gatehouse.
  - porter_lodge: no gatehouse, so no porter's lodge.
  - barracks: household guards sleep in undercroft guard room; no separate barracks block.
  - battlements: country villa with gabled roofs, not a crenellated fortress.
  - war_room: civil residence; affairs of state are held in the Council Hall.
  - counting: estate business handled in study/steward room; no dedicated counting house.
"""
from __future__ import annotations

import math
import random
import zlib

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from .geometry import round_tower
from .strips import (GRAMMAR_MIN_W, LODGING_AREA, SMALL_MIN_W, spread,
                     state_area, state_run)

# THE SPINE. 36-56 m gave every long house in the realm the same length; the
# same draw now buys 30-64, with most houses still about 42 m long.
SPINE_LEN = ((0.00, 30.0), (0.15, 36.0), (0.45, 42.0), (0.75, 50.0), (0.90, 56.0), (1.00, 64.0))
DRUM_BOTH_MIN = 7.5        # across: under this the drum holds ONE room, not two
DRUM_APOTHEM_CAP = 6.2     # and no drum is wider than 12.4 m whatever the table wants

WAIVES = frozenset({
    "courtyard", "gate_passage", "porter_lodge", "barracks",
    "battlements", "war_room", "counting",
})

DEFAULT_OPTIONAL = {
    "still_room": 0.4, "dairy": 0.4, "bakehouse": 0.4, "brewhouse": 0.4,
    "servants_hall": 0.5, "steward_room": 0.4, "study": 0.4,
    "withdrawing_chamber": 0.4, "treasury": 0.3, "library": 0.4,
}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w} if w else dict(DEFAULT_OPTIONAL)
    except Exception:
        return dict(DEFAULT_OPTIONAL)


def _filler_req() -> dict:
    return {
        "kind": "guest_chamber", "label": None, "owners": [],
        "beds": [["Bed", 1]], "near": "lodging_range", "z": None,
    }


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Solve long_house castle plan in local coordinates."""
    from db.castle_plan import (
        GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
        _Draft, _chamber_name, _first_name, _room_role,
    )

    tier = int(manifest["tier"])
    arch_tier = min(tier, 3)
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison

    # --- 8 ROLLS in fixed order off the single rng ---
    # 1. s_pref (2 or 3)
    s_pref = rng.choice((2, 3))

    # 2. mirror (consumed by assemble, never here)
    mirror = rng.random() < 0.5

    # 3. spine_len (36 - 56 m)
    spine_len = round(spread(rng.uniform(36.0, 56.0), 36.0, 56.0, SPINE_LEN), 2)

    # 4. block_depth (12 - 14 m)
    block_depth = round(rng.uniform(12.0, 14.0), 2)

    # 5. bay_count (1 - 3)
    bay_count = rng.randint(1, 3)

    # 6. wing_side (-1 for West, +1 for East)
    wing_side = rng.choice((-1, 1))

    # 7. optional rooms
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights[k] for k in sorted(weights)}

    # 8. style
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.35,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    # --- ONE SILHOUETTE EVERY SEED, UNTIL NOW -------------------------------
    # The long house was the same house each time: a 3.3 m drum, one tower,
    # a straight spine, three 3 m bays, the far 40 % double-banked and a
    # 9.8 m service wing. Everything below comes off crc32 of the seed, so
    # not one of the eight rolls above moves and every world keeps the plan
    # it had for everything that is unchanged.
    def _crc(key: str, mod: int = 100) -> int:
        return zlib.crc32(f"{seed}:{key}".encode()) % mod

    # a 5.6-9.0 m drum: under 2.8 m of apothem the square inscribed in a
    # 12-gon is narrower than the width law's floor and the chapel fails
    drum_apothem = round(2.8 + _crc("drum", 36) / 20.0, 2)
    # THE DRUM HELD BOTH THE CHAPEL AND THE GREAT CHAMBER AND BOTH WERE
    # TWENTY SQUARE METRES. A twelve-sided drum's furnishing rect is only
    # ``apothem/sqrt2`` across, so a 7 m drum gives a 22 m^2 room whatever
    # the tier, and the long house was putting its chapel AND its great
    # chamber in one. Now: a drum under DRUM_BOTH_MIN across holds the
    # Round Chamber alone and the chapel takes a proper bay of the spine
    # off the tier table; a drum at or over it keeps both, and is widened
    # until its own inscribed rect reaches the table's great chamber.
    if 2.0 * drum_apothem >= DRUM_BOTH_MIN:
        want_rect = state_area("great_chamber", tier, LODGING_AREA)
        drum_apothem = round(min(DRUM_APOTHEM_CAP,
                                 max(drum_apothem,
                                     (math.sqrt(want_rect) + 0.2) / math.sqrt(2.0))), 2)
    chapel_in_drum = 2.0 * drum_apothem >= DRUM_BOTH_MIN
    hall_tower = _crc("hall_tower") < 40                          # a second tower
    hall_tower_round = _crc("hall_tower_shape", 2) == 0
    l_spine = _crc("l_spine") < 30                                # the L-shaped house
    bay_span = round(3.0 + _crc("bay_span", 31) / 20.0, 2)        # 3.0-4.5 m across
    bay_count = min(4, bay_count + (1 if _crc("bay_extra") < 40 else 0))
    far_frac = round(0.30 + _crc("far", 31) / 100.0, 2)           # double-banked 30-60 %
    wing_len = round(9.6 + _crc("wing_len", 85) / 10.0, 2)        # 9.6-18.0 m

    # Deterministic themes for guest chamber names (no extra rng draws)
    themes = list(GUEST_THEMES)
    theme_i = [seed % len(themes)]

    # Chamber requirements queue
    chamber_pool = list(chambers)

    lord_owners = list(lord_req.get("owners", [])) if lord_req else []
    lord_cid = lord_owners[0] if lord_owners else None
    lord_name = names.get(lord_cid, "") if lord_cid else ""
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2

    d = _Draft()

    # --- GEOMETRY DIMENSIONS ---
    # Coordinate system:
    # y=0 is South edge (the long south outer wall of the square block).
    # Spine runs North (+y) along x = 0.
    # On z0: spine gallery is 3.0 m wide: x in [-1.5, 1.5].
    # On z1: long gallery is 4.0 m wide: x in [-2.0, 2.0].
    # Block depth: D_blk = block_depth (along y from 0.0 to D_blk).
    # Great Hall needs area >= 150 m^2: width W_hall = max(12.5, round(150.0 / block_depth, 2)).
    D_blk = block_depth
    W_hall = round(max(12.5, state_area("great_hall", tier, LODGING_AREA) / D_blk), 2)

    if wing_side == 1:
        x_hall_0, x_hall_1 = -W_hall, 0.0
        x_scr_0, x_scr_1 = 0.0, 4.0
        x_bstair_0, x_bstair_1 = 4.0, 8.0
        x_ent = 2.0
    else:
        x_hall_0, x_hall_1 = 0.0, W_hall
        x_scr_0, x_scr_1 = -4.0, 0.0
        x_bstair_0, x_bstair_1 = -8.0, -4.0
        x_ent = -2.0

    # THE GREAT STAIR is a straight flight, not a newel: 4 m across by 5 m of
    # run against the screens' outer wall, the proportion of the palace's
    # ``stairs_great``. emit reads a stair rect whose short side clears 3.4 m
    # as "straight", and this archetype had not one straight stair in it (the
    # user, 2026-09-21: stairs should not all be spiral). It projects east of
    # the screens at the block's south corner, where nothing else stands on
    # any storey, so no room gives up a metre for it.
    stair_block_rect = [min(x_bstair_0, x_bstair_1), 0.0, max(x_bstair_0, x_bstair_1), 5.0]

    # --- Z -1: UNDERCROFT (under square block) ---
    d.room("stairs_-1", "Stairs", -1, stair_block_rect, "stairs", "none")

    y_split_u = round(D_blk / 2.0, 2)
    x_split_u = round((x_hall_0 + x_hall_1) / 2.0, 2)

    # Undercroft main store: occupies near half of block footprint
    d.room("undercroft", "Undercroft", -1,
           [min(x_hall_0, x_scr_0), 0.0, max(x_hall_1, x_scr_1), y_split_u],
           "undercroft", "none")

    # North half of block: Gaol, Guard Room, Wine Cellar partitioned left to right
    x_blk_min = min(x_hall_0, x_scr_0)
    x_blk_max = max(x_hall_1, x_scr_1)
    x_gaol_1 = round(x_blk_min + 3.0, 2)
    x_grd_1 = round(x_blk_max - 5.5, 2)

    d.room("gaol", "The Gaol", -1,
           [x_blk_min, y_split_u, x_gaol_1, D_blk],
           "gaol", "none", privacy=2)

    d.room("guard_room", "Guard Room", -1,
           [x_gaol_1, y_split_u, x_grd_1, D_blk],
           "guard_room", "none",
           beds=[("Bunk Bed", max(1, bunks))], owners=garrison, privacy=1)

    d.room("wine_cellar", "Wine Cellar", -1,
           [x_grd_1, y_split_u, x_blk_max, D_blk],
           "wine_cellar", "none")

    d.door("undercroft", "stairs_-1")
    d.door("undercroft", "wine_cellar", locked=True, dc=18, kind="gate")
    d.door("undercroft", "guard_room")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    # --- Z 0: GREAT HALL & SCREENS PASSAGE ---
    d.room("great_hall", "Great Hall", 0,
           [min(x_hall_0, x_hall_1), 0.0, max(x_hall_0, x_hall_1), D_blk],
           "great_hall", "outer", fancy=2)

    d.room("screens", "Screens Passage", 0,
           [min(x_scr_0, x_scr_1), 0.0, max(x_scr_0, x_scr_1), D_blk],
           "mural_passage", "outer")

    d.room("stairs_0", "Stairs", 0, stair_block_rect, "stairs", "none")

    d.door("great_hall", "screens")
    d.door("screens", "stairs_0")

    # Entrance portal on the block's south outer wall (at y = 0.0)
    entrance = {"room": "screens", "x": x_ent, "y": 0.0}

    # --- Z 1: SOLAR, COUNCIL, GARDEROBE & WARDROBE (over hall block) ---
    y_mid_blk = round(D_blk / 2.0, 2)
    # Solar aspect ratio must satisfy short >= 0.55 * long.
    # When y_mid_blk is ~6.0-7.0 m, solar width must be <= 10.5 m to satisfy >= 55%.
    solar_name = f"{lord_name}'s Solar" if lord_name else "The Solar"
    solar_w = 9.5

    if wing_side == 1:
        x_sol_0 = max(x_hall_1, x_scr_1) - solar_w
        x_sol_1 = max(x_hall_1, x_scr_1)
        r_solar = [x_sol_0, 0.0, x_sol_1, y_mid_blk]
        # Remaining west run divided between Garderobe and Wardrobe
        x_gw_mid = round((min(x_hall_0, x_scr_0) + x_sol_0) / 2.0, 2)
        r_gard = [min(x_hall_0, x_scr_0), 0.0, x_gw_mid, y_mid_blk]
        r_ward = [x_gw_mid, 0.0, x_sol_0, y_mid_blk]
    else:
        x_sol_0 = min(x_hall_0, x_scr_0)
        x_sol_1 = min(x_hall_0, x_scr_0) + solar_w
        r_solar = [x_sol_0, 0.0, x_sol_1, y_mid_blk]
        # Remaining east run divided between Wardrobe and Garderobe
        x_gw_mid = round((x_sol_1 + max(x_hall_1, x_scr_1)) / 2.0, 2)
        r_ward = [x_sol_1, 0.0, x_gw_mid, y_mid_blk]
        r_gard = [x_gw_mid, 0.0, max(x_hall_1, x_scr_1), y_mid_blk]

    d.room("solar", solar_name, 1, r_solar, "family_chamber", "outer",
           beds=[("Canopy Bed", 1)], owners=lord_owners,
           privacy=3, fancy=2)

    d.room("garderobe", "The Garderobe", 1, r_gard, "garderobe")
    d.room("wardrobe", "The Wardrobe", 1, r_ward, "wardrobe")

    # Other half (y in [y_mid_blk, D_blk]): Council
    d.room("council", "The Council Hall", 1,
           [min(x_hall_0, x_scr_0), y_mid_blk, max(x_hall_1, x_scr_1), D_blk],
           "council", "outer", fancy=2)

    d.room("stairs_1", "Stairs", 1, stair_block_rect, "stairs", "none")

    d.door("solar", "wardrobe")
    d.door("wardrobe", "garderobe")
    d.door("solar", "council")
    d.door("solar", "stairs_1")

    # --- SERVICE WING (z0 only) ---
    # 90 degrees off spine next to hall block on wing_side:
    # Lobby (kind servery): width 3.0 m, depth along y = 9.8 m
    # Kitchen, buttery, pantry EACH open directly off lobby (Kitchen Law: 3 hops)
    # Larder beyond kitchen.
    y_lobby_0 = D_blk
    y_lobby_1 = round(D_blk + wing_len, 2)
    # the buttery and the pantry take the bays nearest the lobby door and the
    # kitchen everything beyond, so a short wing shortens all three rather
    # than leaving the kitchen 2 m deep and under the width law
    w_bp = round(min(3.6, max(2.9, wing_len * 0.28)), 2)
    y_but_1 = round(y_lobby_0 + w_bp, 2)
    y_pan_1 = round(y_lobby_0 + 2.0 * w_bp, 2)

    if wing_side == 1:
        x_lob_0, x_lob_1 = 1.5, 4.5
        x_bp_0, x_bp_1 = 4.5, 7.5
        x_opt_0, x_opt_1 = 7.5, 10.5
        x_kit_0, x_kit_1 = 4.5, 10.5
        x_lar_0, x_lar_1 = 10.5, 13.5
    else:
        x_lob_0, x_lob_1 = -4.5, -1.5
        x_bp_0, x_bp_1 = -7.5, -4.5
        x_opt_0, x_opt_1 = -10.5, -7.5
        x_kit_0, x_kit_1 = -10.5, -4.5
        x_lar_0, x_lar_1 = -13.5, -10.5

    d.room("servery", "Servery Lobby", 0,
           [min(x_lob_0, x_lob_1), y_lobby_0, max(x_lob_0, x_lob_1), y_lobby_1],
           "servery")

    # Screens doors to lobby at y = D_blk
    d.door("screens", "servery")

    # Buttery
    d.room("buttery", "Buttery", 0,
           [min(x_bp_0, x_bp_1), y_lobby_0, max(x_bp_0, x_bp_1), y_but_1],
           "buttery")

    # Pantry
    d.room("pantry", "Pantry", 0,
           [min(x_bp_0, x_bp_1), y_but_1, max(x_bp_0, x_bp_1), y_pan_1],
           "pantry")

    # Great Kitchen: everything beyond the buttery and pantry
    d.room("kitchen", "Kitchen", 0,
           [min(x_kit_0, x_kit_1), y_pan_1, max(x_kit_0, x_kit_1), y_lobby_1],
           "kitchen", fancy=1)

    # Larder beyond kitchen
    d.room("larder", "Larder", 0,
           [min(x_lar_0, x_lar_1), y_pan_1, max(x_lar_0, x_lar_1), y_lobby_1],
           "larder")

    # Doors directly from lobby to buttery, pantry, kitchen
    d.door("servery", "buttery")
    d.door("servery", "pantry")
    d.door("servery", "kitchen")
    d.door("kitchen", "larder")

    # Optional service rooms beyond buttery/pantry along wing if drawn
    if opt.get("still_room"):
        d.room("still_room", "Still Room", 0,
               [min(x_opt_0, x_opt_1), y_lobby_0, max(x_opt_0, x_opt_1), y_but_1],
               "still_room")
        d.door("buttery", "still_room")
    if opt.get("dairy"):
        d.room("dairy", "Dairy", 0,
               [min(x_opt_0, x_opt_1), y_but_1, max(x_opt_0, x_opt_1), y_pan_1],
               "dairy")
        d.door("pantry", "dairy")

    # --- SPINE, HINGE & DRUM GEOMETRY ---
    y_spine_start = D_blk
    side_opp = -wing_side

    # THE SPINE MAY TURN. One house in three is L-shaped: the far third of
    # the spine turns ninety degrees at an octagonal HINGE — the H-plan's
    # hinge tower — and runs away from the service wing, so the house wraps
    # its garden instead of pointing straight out of it. A straight house
    # keeps the whole spine in one leg, exactly as before.
    hinge_apo = 3.6
    leg_len = spine_len
    arm_len = 0.0
    if l_spine:
        arm_len = max(13.0, round(spine_len * 0.36, 2))
        leg_len = round(max(14.0, spine_len - arm_len), 2)

    def _mk_seg(along_x: bool, sign: float, ox: float, oy: float):
        """A run's own frame: ``u`` along it from the origin, ``v`` across.
        A north leg and an east or west arm both give axis-aligned rects, so
        nothing here carries a yaw."""
        def rect(u0, u1, v0, v1):
            if along_x:
                xs = sorted((ox + sign * u0, ox + sign * u1))
                ys = sorted((oy + v0, oy + v1))
            else:
                xs = sorted((ox + v0, ox + v1))
                ys = sorted((oy + sign * u0, oy + sign * u1))
            return [round(xs[0], 3), round(ys[0], 3), round(xs[1], 3), round(ys[1], 3)]
        return rect

    leg_rect = _mk_seg(False, 1.0, 0.0, y_spine_start)
    cy_hinge = round(y_spine_start + leg_len + hinge_apo, 3)
    arm_rect = _mk_seg(True, float(side_opp), 0.0, cy_hinge)

    # where the drum and its stair stand: at the end of the arm when the
    # house turns, at the end of the leg when it does not
    tip_rect = arm_rect if l_spine else leg_rect
    tip_u0 = hinge_apo if l_spine else 0.0
    tip_u1 = (hinge_apo + arm_len) if l_spine else leg_len
    leg_u1 = leg_len if l_spine else round(leg_len - 2.6, 3)

    stair_drum_rect = tip_rect(tip_u1 - 2.6, tip_u1, -1.3, 1.3)
    if l_spine:
        cx_drum = round(side_opp * (tip_u1 + drum_apothem), 3)
        cy_drum = cy_hinge
    else:
        cx_drum = 0.0
        cy_drum = round(y_spine_start + tip_u1 + drum_apothem, 3)
    y_gallery_end = y_spine_start + leg_u1

    # z0 Spine: 3.0 m wide mural_passage
    d.room("spine_0", "The Long Passage", 0, leg_rect(0.0, leg_u1, -1.5, 1.5),
           "mural_passage")
    d.door("screens", "spine_0")
    d.door("spine_0", "servery")

    # z1 Spine: 4.0 m wide long_gallery
    d.room("long_gallery", "Long Gallery", 1, leg_rect(0.0, leg_u1, -2.0, 2.0),
           "long_gallery", fancy=2)
    d.door("council", "long_gallery")

    # THE HINGE and the arm beyond it
    arm_pass = {0: "spine_0", 1: "long_gallery"}
    if l_spine:
        from .geometry import hinge_tower as _hinge_tower
        h_poly, h_rect = _hinge_tower(0.0, cy_hinge, hinge_apo, 8)
        for z_h in ((0, 1, 2) if s_pref == 3 else (0, 1)):
            hk = f"hinge_{z_h}"
            r_h = d.room(hk, "The Hinge Chamber" if z_h else "The Hinge Lobby",
                         z_h, list(h_rect), "mural_passage", "outer")
            r_h["poly"] = [list(p) for p in h_poly]
            ak = f"arm_{z_h}"
            half = 2.0 if z_h == 1 else 1.5
            d.room(ak, "The Garden Gallery" if z_h == 1 else "The Garden Passage",
                   z_h, arm_rect(hinge_apo, tip_u1 - 2.6, -half, half), "mural_passage")
            d.door(hk, ak)
            arm_pass[z_h] = ak
        d.door("spine_0", "hinge_0")
        d.door("long_gallery", "hinge_1")

    # Drum stair cells
    d.room("drum_stair_0", "Turret Stairs", 0, stair_drum_rect, "stairs", "none")
    d.room("drum_stair_1", "Turret Stairs", 1, stair_drum_rect, "stairs", "none")
    d.door(arm_pass[0], "drum_stair_0")
    d.door(arm_pass[1], "drum_stair_1")
    d.stairs.append(["drum_stair_0", "drum_stair_1"])

    # Drum rooms
    drum_poly, drum_rect = round_tower(cx_drum, cy_drum, drum_apothem, sides=12)
    if chapel_in_drum:
        r_chapel = d.room("chapel", "Chapel", 0, drum_rect, "chapel", fancy=1)
        r_chapel["poly"] = drum_poly
        d.door("drum_stair_0", "chapel")
    else:
        # a narrow drum is one room to a storey: the chapel goes to a bay of
        # the spine, and the ground of the drum is the chamber's own lobby
        r_low = d.room("drum_lower", "The Lower Round Chamber", 0, drum_rect,
                       "antechamber")
        r_low["poly"] = drum_poly
        d.door("drum_stair_0", "drum_lower")

    r_round = d.room("round_chamber", "Round Chamber", 1, drum_rect, "great_chamber", fancy=2)
    r_round["poly"] = drum_poly
    d.door("drum_stair_1", "round_chamber")

    # --- CHAMBERS ALONG THE SPINE ---
    # Chambers 5.5-6.5 m deep, 4.5-6 m wide, single-banked along the leg on
    # the side away from the service wing.
    ch_depth = 6.0

    def _n_cells(run: float, pref: float = 5.2, min_w: float = 4.2) -> int:
        """Cells along a run: never narrower than ``min_w`` and never wider
        than the proportion law allows against a ``ch_depth`` deep chamber."""
        n = max(1, int(round(run / pref)))
        while run / n > ch_depth / 0.56 and run / (n + 1) >= min_w:
            n += 1
        while n > 1 and run / n < min_w:
            n -= 1
        return n

    # THE CHAPEL'S BAY. When the drum would not hold it, the chapel takes the
    # first stretch of the spine's own bank at z0, its run off the tier table
    # against the chamber depth; the storey above keeps its full partition.
    chap_run = 0.0
    if not chapel_in_drum:
        chap_run = round(min(leg_u1 * 0.45,
                             max(GRAMMAR_MIN_W,
                                 state_area("chapel", tier, LODGING_AREA) / ch_depth)), 2)
        if leg_u1 - chap_run < 4.2:
            chap_run = 0.0

    run_cont = leg_u1
    n_cont = _n_cells(run_cont)
    du_cont = run_cont / n_cont
    dy_cont = du_cont
    n_cont_0 = _n_cells(leg_u1 - chap_run) if chap_run else n_cont
    du_cont_0 = (leg_u1 - chap_run) / n_cont_0

    cont_chambers_z1 = []

    def _deal(key, name_z, z, rect, door_to, fancy=1):
        req = chamber_pool.pop(0) if chamber_pool else _filler_req()
        nm = _chamber_name(req, names, themes, theme_i)
        d.room(key, nm, z, rect, _room_role(req["kind"]), "outer",
               beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
               cradles=req.get("cradles", 0),
               reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
               privacy=2, fancy=fancy)
        d.door(door_to, key)
        return nm

    if chap_run:
        r_chapel = d.room("chapel", "Chapel", 0,
                          leg_rect(0.0, chap_run, 1.5 * side_opp,
                                   (1.5 + ch_depth) * side_opp),
                          "chapel", "outer", fancy=1)
        d.door("spine_0", "chapel")
    for i in range(n_cont_0):
        u0_i = round(chap_run + i * du_cont_0, 3)
        u1_i = round(chap_run + (i + 1) * du_cont_0, 3)
        rect_0 = leg_rect(u0_i, u1_i, 1.5 * side_opp, (1.5 + ch_depth) * side_opp)
        _deal(f"ch_cont_z0_{i}", None, 0, rect_0, "spine_0")
    for i in range(n_cont):
        u0_i = round(i * du_cont, 3)
        u1_i = round((i + 1) * du_cont, 3)
        rect_1 = leg_rect(u0_i, u1_i, 2.0 * side_opp, (2.0 + ch_depth) * side_opp)
        _deal(f"ch_cont_z1_{i}", None, 1, rect_1, "long_gallery")
        cont_chambers_z1.append((f"ch_cont_z1_{i}", rect_1,
                                 y_spine_start + u0_i, y_spine_start + u1_i))

    # THE DOUBLE-BANKED STRETCH. A straight house banks the far 30-60 % of
    # its spine on the wing's side; an L-shaped house banks the whole arm,
    # on BOTH sides of it -- except where the arm's inner bank would stand
    # on the leg's own chambers, which reach 7.5 m out from the leg.
    far_runs: list[tuple] = []
    if l_spine:
        far_runs.append(("arm_n", arm_rect, hinge_apo, tip_u1 - 2.6, 1))
        inner_u0 = max(hinge_apo, 1.5 + ch_depth + 0.6)
        if (tip_u1 - 2.6) - inner_u0 >= 5.0:
            far_runs.append(("arm_s", arm_rect, inner_u0, tip_u1 - 2.6, -1))
    else:
        # never over the service wing, which stands on the same side of the
        # spine and is now as much as 18 m long
        far_runs.append(("far", leg_rect,
                         round(max(leg_u1 * (1.0 - far_frac), wing_len + 0.2), 3),
                         leg_u1, wing_side))

    for tag, seg, ua, ub, side in far_runs:
        run_far = ub - ua
        if run_far < 4.2:
            continue
        n_far = _n_cells(run_far)
        du_far = run_far / n_far
        for i in range(n_far):
            u0_i = round(ua + i * du_far, 3)
            u1_i = round(ua + (i + 1) * du_far, 3)
            _deal(f"ch_{tag}_z0_{i}", None, 0,
                  seg(u0_i, u1_i, 1.5 * side, (1.5 + ch_depth) * side), arm_pass[0]
                  if tag.startswith("arm") else "spine_0")
            _deal(f"ch_{tag}_z1_{i}", None, 1,
                  seg(u0_i, u1_i, 2.0 * side, (2.0 + ch_depth) * side), arm_pass[1]
                  if tag.startswith("arm") else "long_gallery")

    # Faith-specific chapel name, wherever the chapel ended up standing
    if faith_id and "chapel" in d.by_key:
        try:
            from db import religion_catalog as _cat
            d.by_key["chapel"]["name"] = _cat.castle_chapel_name(faith_id)
        except Exception:
            pass

    # --- BAYS on z1: bay_count poly rooms of kind "bay" ---
    # Names "First Bay", "Second Bay", "Third Bay"
    bay_names = ("First Bay", "Second Bay", "Third Bay", "Fourth Bay")
    if n_cont >= 4:
        indices = [0, n_cont // 3, (2 * n_cont) // 3, n_cont - 1]
    elif n_cont == 3:
        indices = [0, 1, 2, 0]
    elif n_cont == 2:
        indices = [0, 1, 0, 1]
    else:
        indices = [0, 0, 0, 0]

    chosen_indices = []
    for ix in indices[:bay_count]:
        if ix not in chosen_indices:
            chosen_indices.append(ix)
    for b_idx, ch_i in enumerate(chosen_indices):
        ch_k, ch_rect, y0_b, y1_b = cont_chambers_z1[ch_i]
        y_mid_bay = round((y0_b + y1_b) / 2.0, 3)
        b_name = bay_names[b_idx]
        b_key = f"bay_{b_idx + 1}"

        # 5-point half-octagon poly: bay_span across along y, half that deep
        h_b = min(bay_span, (y1_b - y0_b) - 0.4) / 2.0
        s_b = round(h_b * 0.707, 3)
        sgn = 1.0 if side_opp == 1 else -1.0
        x_w = ch_rect[2] if side_opp == 1 else ch_rect[0]
        poly_b = [
            [x_w, round(y_mid_bay - h_b, 3)],
            [round(x_w + sgn * s_b, 3), round(y_mid_bay - s_b, 3)],
            [round(x_w + sgn * h_b, 3), round(y_mid_bay, 3)],
            [round(x_w + sgn * s_b, 3), round(y_mid_bay + s_b, 3)],
            [x_w, round(y_mid_bay + h_b, 3)],
        ]
        rb = sorted((x_w, round(x_w + sgn * h_b * 0.87, 3)))
        rect_b = [rb[0], round(y_mid_bay - h_b * 0.67, 3), rb[1], round(y_mid_bay + h_b * 0.67, 3)]

        r_bay = d.room(b_key, b_name, 1, rect_b, "bay", fancy=2)
        r_bay["poly"] = poly_b
        d.door(ch_k, b_key)

    # --- STOREY PREFERENCE 3: UPPER STOREY z2 ---
    top_z = 1
    if s_pref == 3:
        top_z = 2
        # Upper gallery over spine
        d.room("spine_2", "Upper Gallery", 2, leg_rect(0.0, leg_u1, -1.5, 1.5),
               "mural_passage")
        if l_spine:
            d.door("spine_2", "hinge_2")

        # Upper block chambers over solar and council, split into 4 well-proportioned rooms
        x_min_b = min(x_hall_0, x_scr_0)
        x_max_b = max(x_hall_1, x_scr_1)
        x_half_b = round((x_min_b + x_max_b) / 2.0, 2)

        req_u1 = chamber_pool.pop(0) if chamber_pool else _filler_req()
        d.room("ch_block_z2_sw", _chamber_name(req_u1, names, themes, theme_i), 2,
               [x_min_b, 0.0, x_half_b, y_mid_blk],
               _room_role(req_u1["kind"]), "outer",
               beds=[tuple(b) for b in req_u1["beds"]], owners=req_u1["owners"],
               cradles=req_u1.get("cradles", 0), privacy=2, fancy=1)

        req_u2 = chamber_pool.pop(0) if chamber_pool else _filler_req()
        d.room("ch_block_z2_se", _chamber_name(req_u2, names, themes, theme_i), 2,
               [x_half_b, 0.0, x_max_b, y_mid_blk],
               _room_role(req_u2["kind"]), "outer",
               beds=[tuple(b) for b in req_u2["beds"]], owners=req_u2["owners"],
               cradles=req_u2.get("cradles", 0), privacy=2, fancy=1)

        req_u3 = chamber_pool.pop(0) if chamber_pool else _filler_req()
        d.room("ch_block_z2_nw", _chamber_name(req_u3, names, themes, theme_i), 2,
               [x_min_b, y_mid_blk, x_half_b, D_blk],
               _room_role(req_u3["kind"]), "outer",
               beds=[tuple(b) for b in req_u3["beds"]], owners=req_u3["owners"],
               cradles=req_u3.get("cradles", 0), privacy=2, fancy=1)

        req_u4 = chamber_pool.pop(0) if chamber_pool else _filler_req()
        d.room("ch_block_z2_ne", _chamber_name(req_u4, names, themes, theme_i), 2,
               [x_half_b, y_mid_blk, x_max_b, D_blk],
               _room_role(req_u4["kind"]), "outer",
               beds=[tuple(b) for b in req_u4["beds"]], owners=req_u4["owners"],
               cradles=req_u4.get("cradles", 0), privacy=2, fancy=1)

        d.room("stairs_2", "Stairs", 2, stair_block_rect, "stairs", "none")
        d.door("ch_block_z2_sw", "ch_block_z2_se")
        d.door("ch_block_z2_sw", "ch_block_z2_nw")
        d.door("ch_block_z2_nw", "ch_block_z2_ne")
        d.door("ch_block_z2_se", "ch_block_z2_ne")
        if wing_side == 1:
            d.door("ch_block_z2_se", "stairs_2")
            d.door("ch_block_z2_ne", "spine_2")
        else:
            d.door("ch_block_z2_sw", "stairs_2")
            d.door("ch_block_z2_nw", "spine_2")
        d.stairs.append(["stairs_1", "stairs_2"])

        # Drum stair and high round chamber on z2
        d.room("drum_stair_2", "Turret Stairs", 2, stair_drum_rect, "stairs", "none")
        d.door(arm_pass.get(2, "spine_2"), "drum_stair_2")
        d.stairs.append(["drum_stair_1", "drum_stair_2"])

        req_d2 = chamber_pool.pop(0) if chamber_pool else _filler_req()
        r_drum2 = d.room("drum_chamber_2", "The High Round Chamber", 2, drum_rect,
                         "guest_chamber", fancy=2)
        r_drum2["poly"] = drum_poly
        d.door("drum_stair_2", "drum_chamber_2")

        # Chambers on z2 along continuous spine side
        for i in range(n_cont):
            u0_i = round(i * du_cont, 3)
            u1_i = round((i + 1) * du_cont, 3)
            _deal(f"ch_cont_z2_{i}", None, 2,
                  leg_rect(u0_i, u1_i, 1.5 * side_opp, (1.5 + ch_depth) * side_opp),
                  "spine_2")
        # and along the arm, where the house turns
        for tag, seg, ua, ub, side in far_runs:
            if not tag.startswith("arm"):
                continue
            run_far = ub - ua
            if run_far < 4.2:
                continue
            n_far = _n_cells(run_far)
            du_far = run_far / n_far
            for i in range(n_far):
                u0_i = round(ua + i * du_far, 3)
                u1_i = round(ua + (i + 1) * du_far, 3)
                _deal(f"ch_{tag}_z2_{i}", None, 2,
                      seg(u0_i, u1_i, 1.5 * side, (1.5 + ch_depth) * side), arm_pass[2])

    # Chaining block stairs
    d.stairs.append(["stairs_-1", "stairs_0"])
    d.stairs.append(["stairs_0", "stairs_1"])

    # --- ESSENTIAL ROLE: SERVANT DORMITORY ---
    # Ensure at least one room is servant_dorm
    has_dorm = any(r["kind"] == "servant_dorm" for r in d.rooms)
    dorm_displaced = []
    if not has_dorm:
        d0_key = "ch_cont_z0_0"
        if d0_key in d.by_key:
            d0 = d.by_key[d0_key]
            # The chamber was dealt a requirement before it was made the dorm
            # (_deal above): its owner -- the first chamber of the spine, most
            # often the consort's -- slept on in the "Servants' Dormitory"
            # (castle-beds round 3: the ruling countess's Count Egil on a
            # dorm bunk). The owners leave with their beds and go through the
            # spill below (THE NOBLE SPILL); the room keeps its outline.
            if d0["owner_cids"]:
                dorm_displaced = list(d0["owner_cids"])
                d0["owner_cids"] = []
                d0["beds"] = []
                d0["cradles"] = 0
            d0["kind"] = "servant_dorm"
            d0["name"] = "Servants' Dormitory"
            if not d0["beds"]:
                d0["beds"] = [["Cot", 4]]

    # --- THE SECOND TOWER at the hall end ---------------------------------
    # Two houses in five carry a tower on the hall block's far corner, round
    # or square, standing through every storey: the long house had exactly
    # one tower (the drum at the far end) on every seed of every world.
    hall_tower_rect = None
    if hall_tower:
        t_a = 3.0
        x_far = (min(x_hall_0, x_scr_0) if side_opp < 0 else max(x_hall_1, x_scr_1))
        tx = sorted((x_far, x_far + side_opp * 2.0 * t_a))
        hall_tower_rect = [round(tx[0], 3), round(D_blk - 2.0 * t_a, 3),
                           round(tx[1], 3), round(D_blk, 3)]
        z_pairs = [(0, "great_hall"), (1, "council")]
        if s_pref == 3:
            z_pairs.append((2, "ch_block_z2_nw" if side_opp < 0 else "ch_block_z2_ne"))
        for z_t, nb in z_pairs:
            if nb not in d.by_key:
                continue
            _deal(f"hall_tower_{z_t}", None, z_t, list(hall_tower_rect), nb, fancy=1)

    # --- PALLETS & SPILL ---
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])

    # House any remaining chamber owners
    spilled_owners = list(dorm_displaced)
    for req in chamber_pool:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req["owners"])
    for dorm in dorms:
        spilled_owners.extend(dorm.get("owners", []))

    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    from db.castle_plan import house_spilled_nobles
    spilled_owners = house_spilled_nobles(d, spilled_owners, manifest)
    if spilled_owners:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Cot" if dorm_rooms else "Straw Pallet", len(spilled_owners)])
        target["owner_cids"].extend(spilled_owners)

    # --- MASSING ---
    # One range box per straight run (spine, block, wing)
    # One tower cyl box for the drum
    # gate box none (entrance is portal in block)
    massing = []
    # Block box
    h_block = 6.0 + 3.2 * (top_z + 1)
    massing.append({
        "kind": "range",
        "x1": min(x_hall_0, x_bstair_0), "y1": 0.0,
        "x2": max(x_hall_1, x_bstair_1), "y2": D_blk,
        "h": h_block, "roof": "gable",
    })
    # Spine box (covering spine and all attached chambers)
    h_spine = 4.5 + 3.2 * top_z
    x_spine_min = -ch_depth - 2.0
    x_spine_max = ch_depth + 2.0
    massing.append({
        "kind": "range",
        "x1": x_spine_min, "y1": D_blk,
        "x2": x_spine_max, "y2": round(y_spine_start + leg_u1, 3),
        "h": h_spine, "roof": "gable",
    })
    if l_spine:
        ax = sorted((side_opp * hinge_apo, side_opp * tip_u1))
        massing.append({
            "kind": "range",
            "x1": round(ax[0], 3), "y1": round(cy_hinge - ch_depth - 2.0, 3),
            "x2": round(ax[1], 3), "y2": round(cy_hinge + ch_depth + 2.0, 3),
            "h": h_spine, "roof": "gable",
        })
        massing.append({
            "kind": "tower",
            "x1": round(-hinge_apo, 3), "y1": round(cy_hinge - hinge_apo, 3),
            "x2": round(hinge_apo, 3), "y2": round(cy_hinge + hinge_apo, 3),
            "h": h_spine + 3.0, "roof": "merlons", "shape": "cyl",
        })
    if hall_tower_rect:
        massing.append({
            "kind": "tower",
            "x1": hall_tower_rect[0], "y1": hall_tower_rect[1],
            "x2": hall_tower_rect[2], "y2": hall_tower_rect[3],
            "h": h_block + 2.5, "roof": "merlons",
            **({"shape": "cyl"} if hall_tower_round else {}),
        })
    # Service wing box
    massing.append({
        "kind": "range",
        "x1": min(x_lob_0, x_lar_1 if wing_side == 1 else x_lar_0),
        "y1": y_lobby_0,
        "x2": max(x_lob_1, x_lar_1 if wing_side == 1 else x_lar_0),
        "y2": y_lobby_1,
        "h": 5.0, "roof": "gable",
    })
    # Drum tower box
    massing.append({
        "kind": "tower",
        "x1": round(cx_drum - drum_apothem, 3), "y1": round(cy_drum - drum_apothem, 3),
        "x2": round(cx_drum + drum_apothem, 3), "y2": round(cy_drum + drum_apothem, 3),
        "h": h_spine + 3.0, "roof": "merlons", "shape": "cyl",
    })

    # Total bounds
    all_rooms = d.rooms
    w_total = round(max(r["rect"][2] for r in all_rooms) - min(r["rect"][0] for r in all_rooms), 2)
    l_total = round(max(r["rect"][3] for r in all_rooms) - min(r["rect"][1] for r in all_rooms), 2)

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": arch_tier,
        "archetype": "long_house",
        "storeys": top_z + 1,
        "width": w_total,
        "length": l_total,
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],
        "style": style,
        "massing": massing,
        "courts": [],
        "rooms": d.rooms,
        "doors": d.doors,
        "stairs": d.stairs,
        "entrance": entrance,
        "_mirror": mirror,
        "_waives": sorted(WAIVES),
    }
