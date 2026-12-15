"""Archetype B — the hall-and-tower (tier 2): a hall house with a pele tower.

An L (or U). The HALL RANGE lies along the south: a screens passage at the low end
(its south door IS the gate), the great hall beside it — one storey, open to
the roof, so nothing is ever laid above its footprint — and, when the parlour
is drawn, a small dais chamber at the high end. The SOLAR TOWER stands at the
high end of the hall and carries the lord's world stacked: undercroft, guard
room and gaol, the council hall at z1, the solar at z2, a lodging floor for kin
at z3 when the tower rolls five storeys, the chapel high in the tower (z4 or z3),
and battlements on top. When round, its corner drum projects outward from the
hall range end. The SERVICE RANGE runs north from the low end, making the L:
a corner bay with the back stair and service passage, then servery with buttery
and pantry on its side, the kitchen third, and only beyond the kitchen the
larder, still room, dairy, etc.; over it a chamber floor (or two) off a passage.

THE STOREY TRADE lives in ``s_pref``: one chamber floor means a LONG service
range, two means a short one. The range grows until the roster's chambers fit
in the floors asked for, capped at ``MAX_SERV_L`` (24 m); past the cap, floors
are raised to 2, and if the roster STILL does not fit, overflow chambers are laid
in a THIRD range at right angles to the service range's far end, parallel to the
hall range (the L becomes a U round a small open yard), with its own stacked
back stair and a passage. What the roster does not fill, reserved guest chambers
do — a strip of open air inside a range is not a plan, it is a hole.

Waived essentials (see WAIVES): a hall house has no courtyard and no gate
passage — you walk off the grass straight into the screens — hence no porter's
lodge either; its garrison sleeps in the tower's guard room, not a barrack
block; and the tier-3 service refinements (larder) are a draw here,
not a fixture.
"""
from __future__ import annotations

import random

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from . import tower_rooms
from .geometry import corner_drum, round_tower
from .strips import (ASPECT_MIN, GRAMMAR_MIN_W, LODGING_AREA, SMALL_MIN_W,
                     slice_run, state_area, state_run)

BAND = (1, 2)              # chamber floors over the service range
BAY_D = 2.4                # the corner bay where the ranges meet
SERV_STAIR_W = 2.2         # the back stair: 2.2 x 2.4, stacked on every floor
TOWER_STAIR_W = 3.2
TOWER_STAIR_D = 3.0
GARDEROBE_W = 1.9
MAX_SERV_L = 24.0          # capped at 24 m (user, 2026-09-20: long thin wing makes no sense)
KITCHEN_WANT = 6.5
FILL_SLACK = 5.2           # slack that earns another service room
PASS_D = 2.2               # passage depth in the third range
U_STAIR_W = 2.4            # back stair in the third range

# Service rooms the catalog may draw into the range, in a fixed order (the
# forced fill walks this list when a long range still has ground to spare).
SERVICE_POOL = (
    ("larder", "Larder", "larder", 3.4),
    ("still_room", "Still Room", "still_room", 3.4),
    ("dairy", "Dairy", "dairy", 4.0),
    ("servants_hall", "Servants' Hall", "servants_hall", 5.6),
    ("steward_room", "Steward's Room", "steward_room", 3.6),
    ("bakehouse", "Bakehouse", "bakehouse", 4.6),
    ("brewhouse", "Brewhouse", "brewhouse", 4.6),
)

DEFAULT_OPTIONAL = {       # used when the catalog has no weight for the tier
    "parlour": 0.6, "well_chamber": 0.7, "study": 0.35, "oratory": 0.3,
    "closet": 0.3, "larder": 0.5, "servery": 0.5, "still_room": 0.35,
    "dairy": 0.3, "servants_hall": 0.4, "steward_room": 0.3,
    "bakehouse": 0.3, "brewhouse": 0.3,
}

WAIVES = frozenset({
    "courtyard", "gate_passage", "porter_lodge", "barracks", "servery",
    "larder", "long_gallery", "counting", "wine_cellar", "war_room",
})

FILLER = {"kind": "guest_chamber", "label": None, "owners": [],
          "beds": [["Bed", 1]], "near": "lodging_range", "z": None}


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w} if w else dict(DEFAULT_OPTIONAL)
    except Exception:
        return dict(DEFAULT_OPTIONAL)


def _pref(req: dict) -> float:
    return CHAMBER_PREF_W.get(req["kind"], 4.0)


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict (un-centred, un-mirrored; assemble finishes it).
    Raises ValueError when the service range cannot seat its own rooms."""
    from db.castle_plan import (GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
                                _Draft, _chamber_name, _first_name, _room_role)

    tier = int(manifest["tier"])
    arch_tier = min(tier, 2)
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison

    # --- rolls (fixed order; the seed is the world's contract) ----------------
    mirror = rng.random() < 0.5                      # which end is the low end
    hall_w = round(rng.uniform(9.0, 11.0), 2)
    range_d = round(rng.uniform(8.0, 9.0), 2)        # the hall range's depth
    # THE HALL IS SIZED BY TIER (strips.STATE_ROOM_AREA). A 9-11 m hall
    # in a 9 m range is 88 m^2, which is a parlour: the run grows until
    # the area is its tier's, the roll keeping its place in the band.
    hall_w = round(max(hall_w, state_area("great_hall",
                                          int(manifest["tier"]), LODGING_AREA)
                       / range_d), 2)
    screens_w = round(rng.uniform(2.3, 2.6), 2)
    weights = _optional_weights(tier)
    opt = {k: rng.random() < p for k, p in weights.items()}
    dais_kind = rng.choice(("parlour", "withdrawing_chamber"))
    tower_t = round(rng.uniform(8.0, 10.0), 2)       # the tower is square
    tower_extra = rng.random() < 0.5                 # five storeys, not four
    chapel_low = rng.random() < 0.35                 # chapel under the council
    s_pref = rng.choice((1, 2))                      # chamber floors wanted
    serv_w = round(rng.uniform(7.2, 8.6), 2)         # the service range's depth

    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.3,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }
    is_round = style["tower_shape"] == "round"
    drum_apothem = round(rng.uniform(0.7, 0.9) * range_d, 2) if is_round else 0.0

    # --- who sleeps where -----------------------------------------------------
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2
    others = [c for c in chambers if c["kind"] != "guest_chamber"]
    guests = [c for c in chambers if c["kind"] == "guest_chamber"]
    tower_reqs: list[dict] = []
    if tower_extra and others:
        # the fifth storey is the family's floor: kin first, then whoever is next
        fam = [i for i, c in enumerate(others) if c["kind"] == "canopy_chamber"]
        rest = [i for i in range(len(others)) if i not in fam]
        take = sorted((fam + rest)[:1 if is_round else 2])
        tower_reqs = [others[i] for i in take]
        others = [c for i, c in enumerate(others) if i not in take]
    range_reqs = others + list(dorms) + guests

    # --- the service range's own rooms ---------------------------------------
    # Buttery and Pantry are placed nearest screens alongside Servery (BP_D = 7.2m)
    BP_D = 7.2
    service_beyond: list[tuple[str, str, str, float]] = []
    if bunks > 6:
        service_beyond.append(("barracks", "Barracks", "barracks", 6.0))
    drawn = [e for e in SERVICE_POOL if opt.get(e[0])]
    rng.shuffle(drawn)
    service_beyond.extend(drawn)
    spare = [e for e in SERVICE_POOL if not opt.get(e[0])]

    def service_run() -> float:
        return BP_D + KITCHEN_WANT + sum(e[3] for e in service_beyond)

    # --- the storey trade: grow the range until the chambers fit --------------
    wants = [_pref(r) for r in range_reqs]

    def floors_needed(length: float) -> int:
        avail = length
        floors, used = 1, 0.0
        for want in wants:
            if used + want > avail + 0.05:
                floors += 1
                used = 0.0
            used += want
        return floors

    serv_l = round(max(BAY_D + service_run(), 16.0), 2)
    while serv_l < MAX_SERV_L and floors_needed(serv_l) > s_pref:
        serv_l = round(min(serv_l + 1.0, MAX_SERV_L), 2)
    s_eff = s_pref
    if floors_needed(serv_l) > s_pref:
        s_eff = 2
        while serv_l < MAX_SERV_L and floors_needed(serv_l) > 2:
            serv_l = round(min(serv_l + 1.0, MAX_SERV_L), 2)
    serv_l = min(serv_l, MAX_SERV_L)
    # a long range earns more service rooms rather than four cavernous ones
    while spare and (serv_l - BAY_D) - service_run() >= FILL_SLACK:
        service_beyond.append(spare.pop(0))

    # --- the frame (every abutting face is the SAME expression) ---------------
    x_h1 = screens_w                       # screens east  / great hall west
    x_h2 = round(x_h1 + hall_w, 2)         # great hall east / dais west
    has_dais = bool(opt.get("parlour"))
    # the dais chamber is as deep as the hall range, so the proportion law
    # wants 55 % of that depth across before it will stand: a 3.6-4.8 m band
    # against an 8.5 m range failed it on half the seeds
    dais_w = (round(max(rng.uniform(3.6, 4.8), ASPECT_MIN * range_d + 0.05), 2)
              if has_dais else 0.0)
    x_t = round(x_h2 + dais_w, 2)          # dais east / tower west
    x_t2 = round(x_t + tower_t, 2)
    y_r = range_d                          # hall range north / service south
    y_b = round(y_r + BAY_D, 2)            # the corner bay's north edge
    y_n = round(y_r + serv_l, 2)           # the service range's north end
    x_sv = round(serv_w - SERV_STAIR_W, 2)    # the back stair's west face
    t_sx = round(x_t + TOWER_STAIR_W, 2)      # the tower stair's east face
    t_ay = round(tower_t - TOWER_STAIR_D, 2)  # the tower's north bay, in y

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    if is_round:
        square_rect = (x_t, 0.0, round(x_t + range_d, 2), range_d)
        t_poly, t_rect, t_bbox = corner_drum(square_rect, "SE", drum_apothem)
        # THE DRUM'S NORTH FACE IS FOUND, NOT COUNTED TO. The stair turret
        # was hung on ``t_poly[3]`` and ``t_poly[2]``, but ``corner_drum``
        # builds its ring with a shapely intersection and GEOS starts that
        # ring wherever it likes: on nine seeds in fifteen those two
        # vertices were points on the ARC, so the turret stood off the drum
        # with no wall in common and the undercroft, the guard room and the
        # council each had a door onto nothing. The face is the cut line at
        # the square's own north edge; its two ends are the only vertices
        # that lie on it.
        _nf = sorted(p[0] for p in t_poly if abs(p[1] - range_d) < 1e-3)
        stair_x1 = _nf[0] if _nf else t_poly[3][0]
        stair_x2 = _nf[-1] if _nf else t_poly[2][0]
        stair_w = round(stair_x2 - stair_x1, 2)
        stair_y1 = range_d
        stair_y2 = round(stair_y1 + stair_w, 2)
        stair_rect = (stair_x1, stair_y1, stair_x2, stair_y2)
        # The stair placed here is only its starting point for a round tower (absorbed into the drum before the massing).
    else:
        def t_stair():
            return (x_t, t_ay, t_sx, tower_t)

        def t_main():
            return (x_t, 0.0, x_t2, t_ay)

        def t_aux():
            return (t_sx, t_ay, x_t2, tower_t)

    # --- the hall range (z0) --------------------------------------------------
    d.room("screens", "Screens Passage", 0, (0.0, 0.0, x_h1, y_r),
           "mural_passage", "outer")
    d.room("great_hall", "Great Hall", 0, (x_h1, 0.0, x_h2, y_r),
           "great_hall", "outer", fancy=2)
    d.door("screens", "great_hall")
    if has_dais:
        d.room("dais", "Parlour" if dais_kind == "parlour" else "Withdrawing Chamber",
               0, (x_h2, 0.0, x_t, y_r), dais_kind, "outer", fancy=2, privacy=1)
        d.door("great_hall", "dais")
        hall_high_end = "dais"
    else:
        hall_high_end = "great_hall"

    # --- the tower: z -1, the undercroft --------------------------------------
    if is_round:
        r = d.room("undercroft", "Undercroft", -1, t_rect, "undercroft", "none")
        r["poly"] = list(t_poly)
        d.room("stairs_t_-1", "Tower Stair", -1, stair_rect, "stairs", "none")
        d.door("undercroft", "stairs_t_-1")
    else:
        d.room("undercroft", "Undercroft", -1, t_main(), "undercroft", "none")
        if opt.get("well_chamber"):
            d.room("well_chamber", "Well Chamber", -1, t_aux(), "well_chamber", "none")
            d.door("undercroft", "well_chamber")
        else:
            d.room("vault", "Vault", -1, t_aux(), "undercroft", "none")
            d.door("undercroft", "vault")
        d.room("stairs_t_-1", "Tower Stair", -1, t_stair(), "stairs", "none")
        d.door("undercroft", "stairs_t_-1")

    # --- the tower: z0, the guard room and the gaol ---------------------------
    if is_round:
        r = d.room("guard_room", "Guard Room", 0, t_rect, "guard_room", "outer",
                   beds=[("Bunk Bed", min(bunks, 6))], owners=garrison[:12], privacy=1)
        r["poly"] = list(t_poly)
        d.room("stairs_t_0", "Tower Stair", 0, stair_rect, "stairs", "none")
        d.door(hall_high_end, "guard_room")
        d.door("guard_room", "stairs_t_0")
    else:
        d.room("guard_room", "Guard Room", 0, t_main(), "guard_room", "outer",
               beds=[("Bunk Bed", min(bunks, 6))], owners=garrison[:12], privacy=1)
        d.room("gaol", "Gaol", 0, t_aux(), "gaol", "outer", privacy=2)
        d.room("stairs_t_0", "Tower Stair", 0, t_stair(), "stairs", "none")
        d.door(hall_high_end, "guard_room")
        d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")
        d.door("guard_room", "stairs_t_0")

    # --- the tower: the council hall, solar, kin, and chapel ------------------
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    z = 1
    # z1: The Council Hall (reached by tower stair, next to hall high end)
    if is_round:
        r = d.room("council", "The Council Hall", z, t_rect, "council", "outer",
                   privacy=0, fancy=2)
        r["poly"] = list(t_poly)
        d.room(f"stairs_t_{z}", "Tower Stair", z, stair_rect, "stairs", "none")
        d.door("council", f"stairs_t_{z}")
    else:
        d.room("council", "The Council Hall", z, t_main(), "council", "outer",
               privacy=0, fancy=2)
        d.room("antechamber", "Ante-chamber", z, t_aux(), "antechamber", "outer",
               fancy=1)
        d.room(f"stairs_t_{z}", "Tower Stair", z, t_stair(), "stairs", "none")
        d.door("council", f"stairs_t_{z}")
        d.door("council", "antechamber")
    z += 1

    # z2: The Solar
    if is_round:
        r = d.room("solar", solar_name, z, t_rect, "family_chamber", "outer",
                   beds=lord_beds, owners=lord_owners, cradles=lord_cradles,
                   privacy=3, fancy=2)
        r["poly"] = list(t_poly)
        d.room(f"stairs_t_{z}", "Tower Stair", z, stair_rect, "stairs", "none")
        d.door("solar", f"stairs_t_{z}")
    else:
        d.room("solar", solar_name, z, t_main(), "family_chamber", "outer",
               beds=lord_beds, owners=lord_owners, cradles=lord_cradles,
               privacy=3, fancy=2)
        d.room(f"stairs_t_{z}", "Tower Stair", z, t_stair(), "stairs", "none")
        d.door("solar", f"stairs_t_{z}")
        gx = round(t_sx + GARDEROBE_W, 2)
        if opt.get("study"):
            d.room("garderobe_solar", "Garderobe", z, (t_sx, t_ay, gx, tower_t),
                   "garderobe", "none")
            d.room("study", "Study", z, (gx, t_ay, x_t2, tower_t), "study",
                   "outer", privacy=2)
            d.door("solar", "garderobe_solar")
            d.door("solar", "study")
        elif opt.get("oratory"):
            d.room("garderobe_solar", "Garderobe", z, (t_sx, t_ay, gx, tower_t),
                   "garderobe", "none")
            d.room("oratory", "Oratory", z, (gx, t_ay, x_t2, tower_t), "oratory",
                   "outer", privacy=2)
            d.door("solar", "garderobe_solar")
            d.door("solar", "oratory")
        else:
            d.room("garderobe_solar", "Garderobe", z, t_aux(), "garderobe", "none")
            d.door("solar", "garderobe_solar")
    z += 1

    if tower_extra:
        # z3 (five storeys): a lodging floor for the lord's kin
        if is_round:
            d.room(f"stairs_t_{z}", "Tower Stair", z, stair_rect, "stairs", "none")
            req = tower_reqs[0] if tower_reqs else dict(FILLER)
            r = d.room("tower_ch_0", _chamber_name(req, names, themes, theme_i), z, t_rect,
                       _room_role(req["kind"]), "outer",
                       beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                       cradles=req.get("cradles", 0),
                       reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                       privacy=3 if req["kind"] == "canopy_chamber" else 2,
                       fancy=2 if req["kind"] == "canopy_chamber" else 1)
            r["poly"] = list(t_poly)
            d.door("tower_ch_0", f"stairs_t_{z}")
        else:
            d.room(f"stairs_t_{z}", "Tower Stair", z, t_stair(), "stairs", "none")
            d.room("wardrobe", "Wardrobe", z, t_aux(), "wardrobe", "outer", privacy=1)
            xm = round(x_t + tower_t / 2.0, 2)
            halves = [(x_t, 0.0, xm, t_ay), (xm, 0.0, x_t2, t_ay)]
            placed = []
            for i, rect in enumerate(halves):
                req = tower_reqs[i] if i < len(tower_reqs) else dict(FILLER)
                key = f"tower_ch_{i}"
                d.room(key, _chamber_name(req, names, themes, theme_i), z, rect,
                       _room_role(req["kind"]), "outer",
                       beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                       cradles=req.get("cradles", 0),
                       reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                       privacy=3 if req["kind"] == "canopy_chamber" else 2,
                       fancy=2 if req["kind"] == "canopy_chamber" else 1)
                placed.append(key)
            d.door(placed[0], f"stairs_t_{z}")
            d.door(placed[0], placed[1])
            d.door(placed[1], "wardrobe")
        z += 1

    # Chapel: high in the tower (z4 if 5 storeys, z3 if 4 storeys)
    if is_round:
        r = d.room("chapel", "Chapel", z, t_rect, "chapel", "outer", fancy=1)
        r["poly"] = list(t_poly)
        d.room(f"stairs_t_{z}", "Tower Stair", z, stair_rect, "stairs", "none")
        d.door("chapel", f"stairs_t_{z}")
    else:
        d.room("chapel", "Chapel", z, t_main(), "chapel", "outer", fancy=1)
        d.room("vestry", "Vestry", z, t_aux(), "oratory", "outer", privacy=1)
        d.room(f"stairs_t_{z}", "Tower Stair", z, t_stair(), "stairs", "none")
        d.door("chapel", f"stairs_t_{z}")
        d.door("chapel", "vestry")
    z += 1

    # --- the tower: battlements ----------------------------------------------
    top_z = z
    if is_round:
        r = d.room("battlements", "Battlements", top_z, t_rect, "battlements", "none")
        r["poly"] = list(t_poly)
        d.room(f"stairs_t_{top_z}", "Tower Stair", top_z, stair_rect, "stairs", "none")
        d.door("battlements", f"stairs_t_{top_z}")
    else:
        d.room("battlements", "Battlements", top_z, t_main(), "battlements", "none")
        d.room("north_walk", "Wall Walk", top_z, t_aux(), "battlements", "none")
        d.room(f"stairs_t_{top_z}", "Tower Stair", top_z, t_stair(), "stairs", "none")
        d.door("battlements", f"stairs_t_{top_z}")
        d.door("battlements", "north_walk")

    # --- the service range: z0, the corner bay and the chain ------------------
    d.room("service_passage", "Service Passage", 0, (0.0, y_r, x_sv, y_b),
           "mural_passage", "outer")
    d.room("stairs_s_0", "Back Stair", 0, (x_sv, y_r, serv_w, y_b), "stairs", "none")
    d.door("screens", "service_passage")
    d.door("great_hall", "service_passage")
    d.door("service_passage", "stairs_s_0")

    u_depth = serv_w
    avail_svc = round(serv_l - BAY_D, 2)
    # Servery, Buttery, Pantry occupy from y_b to y_k
    servery_w = 2.8
    bp_half = round(BP_D / 2.0, 2)
    y_bp_1 = round(y_b + bp_half, 2)
    y_k = round(y_b + BP_D, 2)

    d.room("servery", "Servery", 0, (0.0, y_b, servery_w, y_k), "servery", "outer")
    d.door("service_passage", "servery")
    d.room("buttery", "Buttery", 0, (servery_w, y_b, serv_w, y_bp_1), "buttery", "outer")
    d.door("servery", "buttery")
    d.room("pantry", "Pantry", 0, (servery_w, y_bp_1, serv_w, y_k), "pantry", "outer")
    d.door("servery", "pantry")

    # Kitchen and rooms beyond kitchen from y_k to y_n
    keep = {"barracks"}
    wants_beyond = [KITCHEN_WANT] + [e[3] for e in service_beyond]
    spans_k = slice_run((y_k, y_n), wants_beyond, SMALL_MIN_W)
    while spans_k is None and any(e[0] not in keep for e in service_beyond):
        idx = max(i for i, e in enumerate(service_beyond) if e[0] not in keep)
        service_beyond.pop(idx)
        wants_beyond = [KITCHEN_WANT] + [e[3] for e in service_beyond]
        spans_k = slice_run((y_k, y_n), wants_beyond, SMALL_MIN_W)
    while spans_k is None and service_beyond:
        service_beyond.pop()
        wants_beyond = [KITCHEN_WANT] + [e[3] for e in service_beyond]
        spans_k = slice_run((y_k, y_n), wants_beyond, SMALL_MIN_W)
    if spans_k is None:
        spans_k = [(y_k, y_n)]
        service_beyond.clear()

    while spans_k and (spans_k[0][1] - spans_k[0][0]) < GRAMMAR_MIN_W and service_beyond:
        service_beyond.pop()
        spans_k = slice_run((y_k, y_n), [KITCHEN_WANT] + [e[3] for e in service_beyond], SMALL_MIN_W)
        if spans_k is None:
            spans_k = [(y_k, y_n)]
            service_beyond.clear()

    k_span = spans_k[0]
    d.room("kitchen", "Kitchen", 0, (0.0, k_span[0], serv_w, k_span[1]), "kitchen", "outer")
    d.door("servery", "kitchen")

    chain_beyond = ["kitchen"]
    for (key, name, kind, _w), (v0, v1) in zip(service_beyond, spans_k[1:]):
        d.room(key, name, 0, (0.0, v0, serv_w, v1), kind, "outer")
        chain_beyond.append(key)
    for a, b in zip(chain_beyond, chain_beyond[1:]):
        d.door(a, b)

    last_svc_room = chain_beyond[-1]

    if bunks > 6 and "barracks" in d.by_key:
        d.by_key["barracks"]["beds"].append(["Bunk Bed", bunks - 6])
        d.by_key["barracks"]["owner_cids"].extend(garrison[12:])

    # --- the service range: the chamber floors --------------------------------
    queue = list(range_reqs)
    run = (y_r, y_n)
    avail = y_n - y_r
    for fz in range(1, s_eff + 1):
        d.room(f"stairs_s_{fz}", "Back Stair", fz, (x_sv, y_r, serv_w, y_b),
               "stairs", "none")
        d.room(f"passage_{fz}", "Passage", fz, (x_sv, y_b, serv_w, y_n),
               "mural_passage", "outer")
        d.door(f"passage_{fz}", f"stairs_s_{fz}")
        # Deal the roster along the strip; the first chamber takes the corner bay
        # width (no Tudor closets), so run begins at y_r.
        picked, used = [], 0.0
        while queue and used + _pref(queue[0]) <= avail + 0.05:
            req = queue.pop(0)
            picked.append(req)
            used += _pref(req)
        if not picked and queue:
            picked.append(queue.pop(0))
            used += _pref(picked[0])
        # A genuinely empty strip: fill with 4.0m guest chambers
        if not picked:
            while used + 4.0 <= avail + 0.05:
                picked.append(dict(FILLER))
                used += 4.0
            if not picked:
                picked.append(dict(FILLER))
        # a chamber floor's cells are as deep as the range is wide, so the
        # proportion law binds at BOTH ends: no cell narrower than 55 % of
        # that depth, and none longer than the depth over 55 % either — a
        # 5.3 m deep cell ten metres long read as a corridor and failed the
        # audit on four seeds in fifteen. A strip with too few chambers for
        # its length takes another rather than stretching the ones it has.
        min_ch = round(max(GRAMMAR_MIN_W, ASPECT_MIN * x_sv + 0.05), 2)
        max_ch = max(min_ch, round(x_sv / ASPECT_MIN - 0.05, 2))

        def _cut(p_):
            return slice_run(run, [max(_pref(r), min_ch) for r in p_], min_ch)

        cuts = _cut(picked)
        while (cuts is not None and max(b - a for a, b in cuts) > max_ch
               and (len(picked) + 1) * min_ch <= avail + 1e-6):
            picked.append(dict(FILLER))
            cuts = _cut(picked)
        while cuts is None and len(picked) > 1:
            dropped = picked.pop()
            if dropped.get("kind") != "guest_chamber" or dropped.get("owners"):
                queue.insert(0, dropped)
            cuts = _cut(picked)
        if cuts is None:
            raise ValueError("chamber floor cannot seat a single chamber")
        for i, (req, (v0_c, v1_c)) in enumerate(zip(picked, cuts)):
            key = f"z{fz}c{i}"
            d.room(key, _chamber_name(req, names, themes, theme_i), fz,
                   (0.0, v0_c, x_sv, v1_c), _room_role(req["kind"]), "outer",
                   beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                   cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=3 if req["kind"] == "canopy_chamber" else 2,
                   fancy=2 if req["kind"] == "canopy_chamber" else 1)
            d.door(f"passage_{fz}", key)

    # --- the third range: overflow chambers at right angles to service far end -
    y_u_0 = round(y_n - u_depth, 2)
    y_u_1 = y_n
    has_third_range = bool(queue)
    x_u_end = serv_w
    if has_third_range:
        overflow = list(queue)
        queue.clear()
        w_needed = sum(_pref(r) for r in overflow)
        u_len = round(U_STAIR_W + max(w_needed, 10.0), 2)
        x_stair = round(serv_w + U_STAIR_W, 2)
        x_u_end = round(serv_w + u_len, 2)

        # The stacked back stair: 2.4 m wide, u_depth deep
        d.room("stairs_u_0", "Back Stair", 0, (serv_w, y_u_0, x_stair, y_u_1), "stairs", "none")
        d.room("stairs_u_1", "Back Stair", 1, (serv_w, y_u_0, x_stair, y_u_1), "stairs", "none")
        d.stairs.append(["stairs_u_0", "stairs_u_1"])
        d.door(last_svc_room, "stairs_u_0")
        d.door("passage_1", "stairs_u_1")

        # z=1: passage along yard side (south), overflow chambers along outer side (north)
        d.room("passage_u_1", "North Passage", 1, (x_stair, y_u_0, x_u_end, round(y_u_0 + PASS_D, 2)),
               "mural_passage", "outer")
        d.door("stairs_u_1", "passage_u_1")

        _d_u = y_u_1 - (y_u_0 + PASS_D)
        min_u = round(max(GRAMMAR_MIN_W, ASPECT_MIN * _d_u + 0.05), 2)
        max_u = max(min_u, round(_d_u / ASPECT_MIN - 0.05, 2))

        def _cut_u(o_):
            return slice_run((x_stair, x_u_end), [max(_pref(r), min_u) for r in o_], min_u)

        cuts_u = _cut_u(overflow)
        while (cuts_u is not None and max(b - a for a, b in cuts_u) > max_u
               and (len(overflow) + 1) * min_u <= (x_u_end - x_stair) + 1e-6):
            overflow.append(dict(FILLER))
            cuts_u = _cut_u(overflow)
        while cuts_u is None and len(overflow) > 1:
            overflow.pop()
            cuts_u = _cut_u(overflow)
        if cuts_u is None:
            raise ValueError("third range cannot seat overflow chambers")
        for i, (req, (u0, u1)) in enumerate(zip(overflow, cuts_u)):
            key = f"u_ch_{i}"
            d.room(key, _chamber_name(req, names, themes, theme_i), 1,
                   (u0, round(y_u_0 + PASS_D, 2), u1, y_u_1), _room_role(req["kind"]), "outer",
                   beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                   cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=3 if req["kind"] == "canopy_chamber" else 2,
                   fancy=2 if req["kind"] == "canopy_chamber" else 1)
            d.door("passage_u_1", key)

        # z=0: ground passage and ground service rooms
        d.room("passage_u_0", "Service Passage", 0, (x_stair, y_u_0, x_u_end, round(y_u_0 + PASS_D, 2)),
               "mural_passage", "outer")
        d.door("stairs_u_0", "passage_u_0")

        pool_z0 = [s for s in SERVICE_POOL if s[0] not in d.by_key]
        picked_svc = []
        used_s = 0.0
        avail_u = x_u_end - x_stair
        for s in pool_z0:
            if used_s + s[3] <= avail_u + 0.05:
                picked_svc.append(s)
                used_s += s[3]
        if not picked_svc:
            picked_svc = [("bakehouse", "Bakehouse", "bakehouse", 4.6)]
        cuts_svc = slice_run((x_stair, x_u_end), [s[3] for s in picked_svc], SMALL_MIN_W)
        while cuts_svc is None and len(picked_svc) > 1:
            picked_svc.pop()
            cuts_svc = slice_run((x_stair, x_u_end), [s[3] for s in picked_svc], SMALL_MIN_W)
        if cuts_svc is not None:
            for (skey, sname, skind, _), (u0, u1) in zip(picked_svc, cuts_svc):
                k = skey if skey not in d.by_key else f"u_{skey}"
                d.room(k, sname, 0, (u0, round(y_u_0 + PASS_D, 2), u1, y_u_1), skind, "outer")
                d.door("passage_u_0", k)

    # --- stairs: stacked pairs, z by z ---------------------------------------
    t_levels = sorted({r["z"] for r in d.rooms if r["key"].startswith("stairs_t_")})
    for a, b in zip(t_levels, t_levels[1:]):
        d.stairs.append([f"stairs_t_{a}", f"stairs_t_{b}"])
    for fz in range(0, s_eff):
        d.stairs.append([f"stairs_s_{fz}", f"stairs_s_{fz + 1}"])

    # --- pallets and spill: never leave a non-guest unhoused -------------------
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") \
                else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
    spilled_owners = []
    for req in queue:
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

    # --- THE SOLAR TOWER'S STAIR GOES INSIDE IT ------------------------------
    # The tower was a drum already, but its stair was a box bolted outside the
    # drum, which is not how a hall-and-tower keep was built. tower_rooms moves
    # it inside as a 2.6 m newel cell and cuts the drum's rooms back to it;
    # every key, kind, name and owner stands, and it reverts itself if any door
    # would be left hanging on no wall.
    if is_round:
        tower_rooms.absorb_stair_into_drum(
            d,
            [k for k in ("undercroft", "guard_room", "council", "solar", "tower_ch_0", "chapel", "battlements")
             if k in d.by_key],
            sorted((k for k in d.by_key if k.startswith("stairs_t_")), key=lambda k: d.by_key[k]["z"]))

    # --- massing: gabled ranges, the tower, a porch over the gate -------------
    hall_h = 9.2
    serv_h = 4.6 + 3.2 * s_eff
    tower_h = 3.4 + 3.2 * (top_z + 1)
    massing = [
        {"kind": "range", "x1": 0.0, "y1": 0.0, "x2": x_t, "y2": y_r,
         "h": hall_h, "roof": "gable"},
        {"kind": "range", "x1": 0.0, "y1": y_r, "x2": serv_w, "y2": y_n,
         "h": serv_h, "roof": "gable"},
        {"kind": "tower",
         "x1": t_bbox[0] if is_round else x_t,
         "y1": t_bbox[1] if is_round else 0.0,
         "x2": t_bbox[2] if is_round else x_t2,
         "y2": t_bbox[3] if is_round else tower_t,
         "h": tower_h, "roof": "merlons",
         "shape": "cyl" if is_round else "box"},
        {"kind": "gate", "x1": round(x_h1 / 2 - 1.6, 2), "y1": -3.0,
         "x2": round(x_h1 / 2 + 1.6, 2), "y2": 0.0, "h": 6.0, "roof": "gable"},
    ]
    if has_third_range:
        massing.append({
            "kind": "range", "x1": serv_w, "y1": y_u_0, "x2": x_u_end, "y2": y_n,
            "h": 7.8, "roof": "gable",
        })

    waives = set(WAIVES)
    if is_round:
        waives.update({"gaol", "garderobe"})

    return {
        "version": PLAN_VERSION, "fort_id": fort_id, "seed": seed, "tier": tier,
        "arch_tier": arch_tier, "archetype": "hall_tower", "storeys": top_z + 1,
        "width": round(max(t_bbox[2] if is_round else x_t2, x_u_end), 2),
        "length": round(max(t_bbox[3] if is_round else tower_t, y_n), 2),
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],   # assemble.finish pads it
        "style": style, "massing": massing, "courts": [],
        "rooms": d.rooms, "doors": d.doors, "stairs": d.stairs,
        "entrance": {"room": "screens", "x": round(x_h1 / 2, 3), "y": 0.0},
        "_mirror": mirror,
        "_waives": sorted(waives),
    }
