"""Archetype A — the tower keep (tiers 1-2; the synthetic fallback's shape).

The old ``_solve_tower`` re-expressed under the grammar. What is fixed is the
keep's logic: a hall over an undercroft, a solar floor of state above it,
chamber floors above that, battlements on top, one stair turret piercing every
storey (identical rect on every z, so the client's stair token at the
midpoint of the pair lands inside the turret). What is now ROLLED:

* the storey preference — a lord who wants a squat keep gets a WIDER one
  (the width grows until the chambers fit in the floors he asked for);
  a tall keep is narrow. That is the storey trade, in the one archetype
  where it is purely a width;
* the turret side (east or west: the whole plan mirrors; the gate stays south);
* the order of the service rooms on the hall floor and of the three rooms
  of state on the solar floor;
* the optional rooms: a larder, still room or dairy in the service band, a
  study off the solar floor, a treasury in the undercroft;
* THE KEEP SHAPE. Every tier-1 keep used to be the same near-square block
  (the user, 2026-09-21: "tier 1 is always square"). It is now one of four:
  a square block (half of them), an OBLONG hall-keep 1.4-1.6 : 1 with its
  long side east-west (the White Tower's proportion), a ROUND drum of 12-16
  sides (Conisbrough, Pembroke) or a POLYGONAL octagon (Odiham). The drum
  keeps lay their rooms in the SQUARE inscribed in the drum, exactly as the
  cross-wall split does today; the ring of masonry outside that square is
  wall, not floor, which is what a real drum keep's 3-4 m walls are.

  The shape is NOT an rng draw. The roll order and draw count off ``rng``
  are a contract (assemble re-rolls the same seed and both boots must agree
  on every castle), so the shape and its parameters come off
  ``zlib.crc32(f"{seed}:...")`` instead and no existing roll moves.

  The storey trade pays for it (budget.floors_for_run, as the contract asks):
  an oblong keep is WIDER, so its floors are longer and it needs fewer of
  them; a drum cannot grow past the square its apothem inscribes without the
  floor ceasing to be square, so it trades footprint for one more storey
  instead of width.

Deferred (documented, not forgotten): a turret at a SOUTH corner needs the
entrance to leave the hall's south wall for a screens passage; that is
archetype B's shape, not a roll of A.
"""
from __future__ import annotations

import math
import random
import zlib

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import budget as _budget
from . import geometry as G
from .strips import GRAMMAR_MIN_W, SMALL_MIN_W, role_run, slice_run, spread

# The keep's own weighted sizes. The base width came off a five-way choice of
# +/- 1.5 m and the plan ratio off a quarter of a point, so every tower keep
# in the realm was the same block; the DRAW is unchanged and only what it
# buys has widened, with the mass still on the middle.
BASE_W_STEPS = (-3.5, -1.0, 0.0, 2.0, 5.0)
KEEP_RATIO = ((0.00, 1.05), (0.18, 1.20), (0.52, 1.35), (0.80, 1.55), (1.00, 1.90))

BAND = (1, 3)               # chamber floors above the solar floor
MAX_W = 28.0
# the shape of the block, in percentage points off crc32 (never off rng)
KEEP_SHAPES = (("square", 50), ("oblong", 25), ("round", 15), ("polygonal", 10))
# An oblong or drum keep is still bound by the small rooms that flank the
# stair turret: the gaol and the servery sit between ``yc`` and ``ys`` and
# SMALL_MIN_W (2.8) is their floor, which needs about 14 m of length.
SHAPED_MIN_L = 14.0
MAX_STRIP_DEPTH = 8.5       # calc_dims' cap, quoted here for the drum's width cap
DEFAULT_OPTIONAL = {        # used when the catalog has no weight for the tier
    "larder": 0.5, "still_room": 0.3, "dairy": 0.25, "study": 0.35, "treasury": 0.3,
}
WAIVES = frozenset({"courtyard", "gate_passage", "porter_lodge", "barracks",
                    "larder", "servery", "mural_passage", "long_gallery",
                    "counting", "wine_cellar", "war_room"})


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER  # written by another brief
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w} if w else dict(DEFAULT_OPTIONAL)
    except Exception:
        return dict(DEFAULT_OPTIONAL)


def _state_widths(w: float, strip_depth: float) -> tuple[float, float, float]:
    """(solar, council, chapel) widths across the solar floor's front strip
    of a keep `w` wide: each keeps its floor (1:1.8 on the strip), the excess
    goes 50/30/20. THE ROLE MINIMUM (strips.role_min): the council hall must
    hold its board and a council's seats. A front strip too shallow to give
    its long side gives it the run instead, taken from the solar's and the
    chapel's share of the excess (never below their own floor); what still
    falls short is the furnishing's to fit (castle_plan's smaller set)."""
    min_state_w = max(GRAMMAR_MIN_W, strip_depth / 1.8)
    excess_w = max(0.0, w - 3 * min_state_w)
    w_solar = min_state_w + 0.50 * excess_w
    w_council = min_state_w + 0.30 * excess_w
    w_chapel = min_state_w + 0.20 * excess_w
    need_council = role_run("council", strip_depth)
    if w_council < need_council:
        room_s = max(0.0, w_solar - min_state_w)
        room_c = max(0.0, w_chapel - min_state_w)
        give = min(need_council - w_council, room_s + room_c)
        if give > 0.0 and room_s + room_c > 0.0:
            w_solar -= give * room_s / (room_s + room_c)
            w_chapel -= give * room_c / (room_s + room_c)
            w_council += give
    return w_solar, w_council, w_chapel


def _keep_shape(seed: int) -> str:
    """Square / oblong / round / polygonal at 50 / 25 / 15 / 10, off crc32 of
    the seed so the rng's draw ORDER and COUNT are untouched."""
    roll = zlib.crc32(f"{seed}:keep_shape".encode()) % 100
    acc = 0
    for name, pct in KEEP_SHAPES:
        acc += pct
        if roll < acc:
            return name
    return "square"


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict (un-centred, un-mirrored; assemble finishes it).
    Raises ValueError when the roster cannot be housed at MAX_W."""
    from db.castle_plan import (GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
                                _Draft, _chamber_name, _first_name, _room_role)

    tier = int(manifest["tier"])
    arch_tier = min(tier, 2)
    dem = _budget.demand_of(manifest)
    lord_req, chambers, dorms, garrison_req = dem.lord, dem.chambers, dem.dorms, dem.garrison
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    others = [c for c in chambers if c["kind"] != "officer_chamber"]

    # --- rolls ---------------------------------------------------------------
    s_pref = rng.choice((1, 2, 2, 3, 3))          # chamber floors wanted
    mirror = rng.random() < 0.5
    base_w = (14.0 if arch_tier == 1 else 18.0) + rng.choice(BASE_W_STEPS)
    w = max(13.0, base_w)
    stair_w = round(rng.uniform(3.0, 4.4), 2)
    weights = _optional_weights(tier)
    opt = {k: rng.random() < p for k, p in weights.items()}
    # the storey trade: grow the width until the chambers fit in s_pref floors
    l_ratio = spread(rng.uniform(1.15, 1.65), 1.15, 1.65, KEEP_RATIO)
    yc_ratio = rng.uniform(0.045, 0.075)
    # --- the keep's shape, off crc32: NOT a draw, so no roll above moves ----
    keep_shape = _keep_shape(seed)
    oblong_ratio = 1.40 + (zlib.crc32(f"{seed}:oblong".encode()) % 21) / 100.0   # 1.40-1.60
    drum_sides = (8 if keep_shape == "polygonal"
                  else 12 + zlib.crc32(f"{seed}:drum_sides".encode()) % 5)       # 12-16
    is_drum = keep_shape in ("round", "polygonal")

    def calc_dims(w_: float) -> tuple[float, float, float]:
        # Cap the strip depth: choose length so each strip is at most 8.5 m deep
        # (length <= 2 x 8.5 + 2 x yc). Also limit depth if w is small so state rooms stay <= 1:1.8.
        max_sd = min(MAX_STRIP_DEPTH, max(6.0, (w_ - 0.3) * 1.8 / 3.0))
        max_l = round(2.0 * max_sd / (1.0 - 2.0 * yc_ratio), 1)
        if keep_shape == "oblong":
            # long EAST-WEST: the run each floor offers grows, the strips do
            # not get deeper, so nothing the width law measures changes
            raw_l = round(max(SHAPED_MIN_L, w_ / oblong_ratio), 1)
        elif is_drum:
            raw_l = round(w_, 1)          # the SQUARE inscribed in the drum
        else:
            raw_l = round(w_ * l_ratio, 1)
        l_ = min(raw_l, max_l)
        yc_ = round(l_ * yc_ratio, 3)
        while (l_ / 2.0 - yc_) > max_sd + 1e-4:
            l_ = round(l_ - 0.1, 1)
            yc_ = round(l_ * yc_ratio, 3)
        sd_ = round(l_ / 2.0 - yc_, 3)
        return l_, yc_, sd_

    def get_run(sd_: float) -> float:
        run_ = sum(max(CHAMBER_PREF_W.get(c["kind"], 4.0), sd_ / 1.7) for c in others)
        run_ += sum(max(CHAMBER_PREF_W["servant_dorm"], sd_ / 1.7) for _ in dorms)
        return run_

    def per_floor(w_: float) -> float:
        return w_ + (w_ - stair_w - 1.9)   # front strip + back strip

    # THE STOREY TRADE, shape by shape. A drum may not grow past the width at
    # which its inscribed square stops being square (the 8.5 m strip cap), so
    # it buys height instead of footprint; an oblong starts wide enough that
    # its length clears SHAPED_MIN_L at the rolled ratio.
    w_cap = MAX_W
    if is_drum:
        w_cap = min(MAX_W, round(2.0 * MAX_STRIP_DEPTH / (1.0 - 2.0 * yc_ratio), 1))
        w = min(max(w, SHAPED_MIN_L), w_cap)
    elif keep_shape == "oblong":
        w = max(w, SHAPED_MIN_L * oblong_ratio)
    band_hi = BAND[1] + (1 if is_drum else 0)

    def state_fits(w_: float, sd_: float) -> bool:
        # THE COUNCIL SEATS TEN (strips.role_min): the solar floor's front
        # strip lays the solar, the council and the chapel across `w`
        # (_state_widths). A keep too narrow to give the council its board's
        # run (a 13 m tier-1 keep left it a 4.6 m strip seating 8), or a state
        # room its own role minimum, grows, as it does for its chambers. It
        # grows no further: the council outranks the solar (ranks.py, user
        # 11-30: "I didn't mean for a solar to be bigger than a council
        # hall"), so CHAIRS3's "the solar at least as wide as the council" is
        # gone, and the rank rule deals the floor's spaces after.
        s_, c_, _h = _state_widths(w_, sd_)
        return (c_ >= role_run("council", sd_) - 1e-6
                and s_ >= role_run("family_chamber", sd_) - 1e-6
                and _h >= role_run("chapel", sd_) - 1e-6)

    while w < w_cap:
        length, yc, strip_depth = calc_dims(w)
        others_run = get_run(strip_depth)
        if (_budget.floors_for_run(others_run, per_floor(w)) <= s_pref
                and state_fits(w, strip_depth)):
            break
        w += 2.0
    if is_drum:
        w = min(w, w_cap)

    length, yc, strip_depth = calc_dims(w)
    others_run = get_run(strip_depth)
    s_eff = max(BAND[0], min(band_hi, _budget.floors_for_run(others_run, per_floor(w))))
    stair_l = min(3.8, max(3.0, length * rng.uniform(0.14, 0.19)))
    xs = round(w / 2 - stair_w, 3)
    ys = round(length / 2 - stair_l, 3)

    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.35,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    def stair_rect():
        return (xs, ys, w / 2, length / 2)

    # --- z -1 : undercroft -------------------------------------------------------
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2
    d.room("undercroft", "Undercroft Stores", -1, (-w / 2, -length / 2, w / 2, yc),
           "undercroft", "none")
    back_w = xs - (-w / 2)
    cx = -w / 2
    if bunks > 6:
        widths = [back_w * 0.24, back_w * 0.32, back_w * 0.44]
    else:
        widths = [back_w * 0.35, 0.0, back_w * 0.65]
    # a treasury takes a slice off the well chamber when drawn
    treasury_w = 0.0
    if opt.get("treasury") and widths[0] - 3.0 >= SMALL_MIN_W:
        treasury_w = 3.0
    d.room("well_chamber", "Well Chamber", -1,
           (cx, yc, round(cx + widths[0] - treasury_w, 3), length / 2), "well_chamber", "none")
    cx = round(cx + widths[0] - treasury_w, 3)
    if treasury_w:
        d.room("treasury", "Treasury", -1, (cx, yc, round(cx + treasury_w, 3), length / 2),
               "treasury", "none", privacy=3)
        cx = round(cx + treasury_w, 3)
    if widths[1]:
        d.room("garrison_quarters", "Garrison Quarters", -1,
               (cx, yc, cx + widths[1], length / 2), "barracks", "none",
               beds=[("Bunk Bed", bunks - 6)], owners=garrison[12:], privacy=1)
        cx += widths[1]
    d.room("guard_room", "Guard Room", -1, (cx, yc, xs, length / 2), "guard_room", "none",
           beds=[("Bunk Bed", min(bunks, 6))], owners=garrison[:12], privacy=1)
    d.room("gaol", "Gaol", -1, (xs, yc, w / 2, ys), "gaol", "none", privacy=2)
    d.room("stairs_-1", "Stairs", -1, stair_rect(), "stairs", "none")
    d.door("undercroft", "well_chamber")
    if treasury_w:
        d.door("undercroft", "treasury", locked=True, dc=18, kind="gate")
    if widths[1]:
        d.door("undercroft", "garrison_quarters")
        d.door("garrison_quarters", "guard_room")
    d.door("undercroft", "guard_room")
    d.door("guard_room", "stairs_-1")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    # --- z 0 : the great hall ----------------------------------------------------
    d.room("great_hall", "Great Hall", 0, (-w / 2, -length / 2, w / 2, yc),
           "great_hall", "outer", fancy=2)
    service: list[tuple[str, str, str, float]] = []   # (key, name, kind, want)
    if arch_tier == 1:
        service = [("buttery", "Buttery & Pantry", "buttery", 4.0)]
    else:
        pair = [("buttery", "Buttery", "buttery", 3.4), ("pantry", "Pantry", "pantry", 3.4)]
        rng.shuffle(pair)
        service = pair
    for key, name, kind, want in (("larder", "Larder", "larder", 3.2),
                                  ("still_room", "Still Room", "still_room", 3.2),
                                  ("dairy", "Dairy", "dairy", 3.2)):
        if opt.get(key):
            service.append((key, name, kind, want))
    rng.shuffle(service)
    # the kitchen is always LAST (east), against the servery
    kitchen_want = 6.0
    spans = slice_run((-w / 2, xs), [s[3] for s in service] + [kitchen_want], SMALL_MIN_W)
    essential_keys = {"buttery", "pantry"}
    while (spans is None or (spans and spans[-1][1] - spans[-1][0] < GRAMMAR_MIN_W - 1e-6)) and any(k not in essential_keys for k, *_ in service):
        # drop an OPTIONAL room (never the buttery or pantry)
        idx = max(i for i, (k, *_) in enumerate(service) if k not in essential_keys)
        service.pop(idx)
        spans = slice_run((-w / 2, xs), [s[3] for s in service] + [kitchen_want], SMALL_MIN_W)
    if spans is None:
        raise ValueError("hall floor too narrow for its service rooms")
    z0_back = []
    for (key, name, kind, _), (u0, u1) in zip(service, spans):
        d.room(key, name, 0, (u0, yc, u1, length / 2), kind)
        z0_back.append(key)
    u0, u1 = spans[-1]
    d.room("kitchen", "Kitchen", 0, (u0, yc, u1, length / 2), "kitchen")
    z0_back.append("kitchen")
    d.room("servery", "Servery", 0, (xs, yc, w / 2, ys), "servery")
    d.room("stairs_0", "Stairs", 0, stair_rect(), "stairs", "none")
    for key in z0_back:
        d.door("great_hall", key)
    for a, b in zip(z0_back, z0_back[1:]):
        d.door(a, b)
    d.door("great_hall", "servery")
    d.door("kitchen", "servery")
    d.door("servery", "stairs_0")

    # --- chamber floors -------------------------------------------------------------
    def chamber_floor(z, front_reqs_in, back_reqs_in, front_fixed=None, back_fixed_first=None):
        d.room(f"passage_{z}", "Passage", z, (-w / 2, -yc, xs, yc), "mural_passage", "none")
        d.room(f"stairs_{z}", "Stairs", z, stair_rect(), "stairs", "none")
        d.room(f"landing_{z}", "Landing", z, (xs, -yc, w / 2, ys), "mural_passage", "none")
        d.door(f"passage_{z}", f"landing_{z}")
        d.door(f"landing_{z}", f"stairs_{z}")
        spill = []

        def slice_strip(strip, reqs, prefix, outer="N"):
            x1, y1, x2, y2 = strip
            s_depth = abs(y2 - y1)
            min_w = max(GRAMMAR_MIN_W, s_depth / 1.7)
            cx_ = x1
            leftover = list(reqs)
            placed = []
            filler = {"kind": "guest_chamber", "label": None, "owners": [],
                      "beds": [["Bed", 1]], "near": "lodging_range", "z": None}
            while True:
                # An empty strip is not a void inside the keep: what the roster
                # does not fill, reserved guest chambers do (the sketch showed
                # a top floor with one lonely room and open air beside it).
                req = leftover[0] if leftover else filler
                want = max(CHAMBER_PREF_W.get(req["kind"], 4.0), s_depth / 1.7)
                remain = round(x2 - cx_, 3)
                if remain < min_w:
                    if placed:
                        prev = placed[-1]
                        prev["rect"] = (prev["rect"][0], prev["rect"][1], x2, prev["rect"][3])
                        d.by_key[prev["key"]]["rect"] = prev["rect"]
                        break
                    width = remain
                else:
                    width = min(want, remain)
                    if remain - width < min_w:
                        width = remain
                key = f"{prefix}_{len(placed)}"
                name = _chamber_name(req, names, themes, theme_i)
                r = d.room(key, name, z, (round(cx_, 3), y1, round(cx_ + width, 3), y2),
                           _room_role(req["kind"]), "outer",
                           beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                           cradles=req.get("cradles", 0),
                           reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                           privacy=3 if req["kind"] == "canopy_chamber" else 2,
                           fancy=2 if req["kind"] == "canopy_chamber" else 1, outer=outer)
                # the east end of the front strip stands under the LANDING
                from .geometry import door_point as _dp2
                if _dp2(r["rect"], d.by_key[f"passage_{z}"]["rect"], min_span=0.9):
                    d.door(f"passage_{z}", key)
                else:
                    d.door(f"landing_{z}", key)
                placed.append(r)
                if leftover:
                    leftover.pop(0)
                cx_ += width
                if cx_ >= x2 - 1e-4:
                    break
            return placed, leftover

        if front_fixed:
            fx = -w / 2
            for i, (key, name, kind, frac, extras) in enumerate(front_fixed):
                x_end = w / 2 if i == len(front_fixed) - 1 else round(fx + w * frac, 3)
                rect = (fx, -length / 2, x_end, -yc)
                d.room(key, name, z, rect, kind, "outer", outer="S", **extras)
                # The east end of the front strip stands under the LANDING,
                # not the passage: a room there may share less than a door's
                # width with the passage. Door to whichever it truly shares.
                from .geometry import door_point as _dp
                if _dp(rect, d.by_key[f"passage_{z}"]["rect"], min_span=0.9):
                    d.door(f"passage_{z}", key)
                else:
                    d.door(f"landing_{z}", key)
                fx = x_end
        else:
            _, spill_f = slice_strip((-w / 2, -length / 2, w / 2, -yc), front_reqs_in,
                                     f"z{z}f", outer="S")
            spill.extend(spill_f)
            front_reqs_in = []
        gd_w = round(rng.uniform(1.7, 2.4), 2)
        d.room(f"garderobe_{z}", "Garderobe", z, (-w / 2, yc, -w / 2 + gd_w, length / 2),
               "garderobe", "none")
        d.door(f"passage_{z}", f"garderobe_{z}")
        bx = -w / 2 + gd_w
        if back_fixed_first:
            key, name, kind, width = back_fixed_first
            d.room(key, name, z, (bx, yc, bx + width, length / 2), kind, "outer", privacy=2)
            d.door(f"passage_{z}", key)
            bx += width
        back_reqs = (front_reqs_in or []) + list(back_reqs_in)
        _, spill_b = slice_strip((bx, yc, xs, length / 2), back_reqs, f"z{z}b", outer="N")
        spill.extend(spill_b)
        return spill

    # z1 — the solar floor. Solar, council, chapel in a ROLLED order (the rank
    # rule below deals the grandest space to the council). None of the three
    # rooms may exceed 1:1.8.
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    w_solar, w_council, w_chapel = _state_widths(w, strip_depth)   # (state_fits sized the keep for them)
    state = [
        ("solar", solar_name, "family_chamber", w_solar / w,
         {"beds": lord_beds, "owners": lord_owners, "privacy": 3, "fancy": 2,
          "cradles": lord_cradles}),
        ("council", "The Council Hall", "council", w_council / w, {"privacy": 0, "fancy": 2}),
        ("chapel", "Chapel", "chapel", w_chapel / w, {"fancy": 1}),
    ]
    order = rng.choice(([0, 1, 2], [2, 0, 1], [1, 0, 2], [0, 2, 1]))
    front_fixed = [state[i] for i in order]
    wardrobe_req = {"kind": "officer_chamber", "label": "Wardrobe", "owners": [],
                    "beds": [], "near": None, "z": None}
    study = ("study", "Study", "study", 3.0) if opt.get("study") else None
    spill = chamber_floor(1, None, [wardrobe_req] + officers, front_fixed=front_fixed,
                          back_fixed_first=study)
    d.by_key["z1b_0"]["kind"] = "wardrobe"
    d.by_key["z1b_0"]["name"] = "Wardrobe"
    # THE RANK RULE (ranks.py): the front strip was cut for the solar, the
    # council and the chapel and the back strip for what is left, so a
    # wardrobe or a steward's chamber that took the back strip's slack was
    # the biggest room on the floor (user 11-30, T1 s6 / s8 / s23). The two
    # strips' spaces are dealt by rank instead: the council, the solar, the
    # chapel take the largest that hold them, wherever they stand.
    from .ranks import deal
    deal(d.rooms, d.doors, tops=("council", "solar", "chapel"))
    d.by_key = {r["key"]: r for r in d.rooms}

    guests = [c for c in others if c["kind"] == "guest_chamber"]
    non_guests = [c for c in others if c["kind"] != "guest_chamber"]
    remaining = ([r for r in spill if r.get("label") != "Wardrobe"] + non_guests + dorms + guests)
    z = 2
    while remaining and z - 2 < max(s_eff, band_hi):
        half = max(1, len(remaining) // 2)
        remaining = chamber_floor(z, remaining[:half], remaining[half:])
        z += 1
    # the roll may ask for MORE floors than the chambers need: an empty chamber
    # floor is a lodging floor with guest rooms reserved, never a void
    while z - 2 < s_eff:
        filler = [{"kind": "guest_chamber", "label": None, "owners": [], "beds": [["Bed", 1]],
                   "near": "lodging_range", "z": None} for _ in range(4)]
        chamber_floor(z, filler[:2], filler[2:])
        z += 1
    spilled_owners = []
    for req in remaining:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req["owners"])
    top = z

    # --- battlements ------------------------------------------------------------------
    d.room("battlements", "Battlements Walk", top, (-w / 2, -length / 2, w / 2, ys),
           "battlements", "none")
    d.room("north_walk", "North Walk", top, (-w / 2, ys, xs, length / 2), "battlements", "none")
    d.room(f"stairs_{top}", "Stairs", top, stair_rect(), "stairs", "none")
    d.door("battlements", "north_walk")
    d.door("battlements", f"stairs_{top}")

    levels = sorted({r["z"] for r in d.rooms})
    for a, b in zip(levels, levels[1:]):
        ka, kb = f"stairs_{a}", f"stairs_{b}"
        if ka in d.by_key and kb in d.by_key:
            d.stairs.append([ka, kb])

    # --- pallets & spill ------------------------------------------------------------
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

    # --- massing ----------------------------------------------------------------------
    top_z = max((r["z"] for r in d.rooms), default=2)
    keep_h = 6.0 + 3.4 * (top_z + 1)
    gate_y0 = -length / 2 - 3.2
    if is_drum:
        # the drum: the rooms fill the square inscribed in it, the ring
        # outside that square is the keep's own (very thick) wall
        apothem = (w / 2.0 + 0.1) * math.sqrt(2.0)
        drum_poly, _drum_rect = G.round_tower(0.0, 0.0, apothem, sides=drum_sides)
        dxs = [p[0] for p in drum_poly]
        dys = [p[1] for p in drum_poly]
        massing = [{"kind": "tower", "x1": round(min(dxs), 3), "y1": round(min(dys), 3),
                    "x2": round(max(dxs), 3), "y2": round(max(dys), 3),
                    "h": keep_h, "roof": "merlons", "shape": "cyl"}]
        gate_y0 = round(-apothem - 3.2, 3)   # the forebuilding reaches the drum wall
    else:
        massing = [{"kind": "range", "x1": -w / 2, "y1": -length / 2, "x2": w / 2, "y2": length / 2,
                    "h": keep_h, "roof": "merlons"}]
    massing.append({"kind": "tower", "x1": xs, "y1": ys, "x2": w / 2, "y2": length / 2,
                    "h": keep_h + 4.2, "roof": "merlons",
                    "shape": "cyl" if style["tower_shape"] == "round" or is_drum else "box"})
    massing.append({"kind": "gate", "x1": -2.8, "y1": gate_y0, "x2": 2.8,
                    "y2": -length / 2 + 0.6, "h": 6.5, "roof": "gable"})
    # the chapel apse projects from wherever the chapel landed on the solar
    # floor, front or back (the rank rule may deal it the back strip) — a
    # drum has no front to project from, the wall swallows it
    if not is_drum:
        ch = d.by_key["chapel"]["rect"]
        _ap1, _ap2 = ch[0] + 0.9, ch[2] - 0.9
        _back = ch[1] > 0.0
        if _ap2 - _ap1 >= 1.4:
            massing.append({"kind": "range", "x1": _ap1, "x2": _ap2, "h": 5.5, "roof": "gable",
                            "y1": length / 2 - 0.4 if _back else -length / 2 - 2.4,
                            "y2": length / 2 + 2.4 if _back else -length / 2 + 0.4})

    return {
        "version": PLAN_VERSION, "fort_id": fort_id, "seed": seed, "tier": tier,
        "arch_tier": arch_tier, "archetype": "tower", "keep_shape": keep_shape,
        "storeys": top_z + 1,
        "width": w, "length": length,
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],   # assemble.finish pads by footprint
        "style": style, "massing": massing, "courts": [],
        "rooms": d.rooms, "doors": d.doors, "stairs": d.stairs,
        "entrance": {"room": "great_hall", "x": 0.0, "y": -length / 2.0},
        "_mirror": mirror,
        # a tier-1 keep has one 'Buttery & Pantry' (kind buttery)
        "_waives": sorted(WAIVES | ({"pantry"} if arch_tier == 1 else set())),
    }
