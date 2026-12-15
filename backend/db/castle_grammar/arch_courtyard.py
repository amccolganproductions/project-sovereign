"""Archetype D — the courtyard house (tier 3; Hurstmonceux's shape).

ONE big court, four ranges round it, a tower at every corner. What makes this
archetype itself is that nothing is free-standing: the ranges ARE the curtain,
the court is the only outdoor room, and every chamber reaches its stair by a
gallery rather than by walking through a neighbour's bedroom.

The skeleton is an exact tiling, which is the whole reason the doors land on
real walls::

    corner block | ------ range ------ | corner block
    range        |        COURT        | range
    corner block | ------ range ------ | corner block

Every face is written as ONE expression (``x_w_in`` is the west range's court
face AND the court's west edge AND the south range's west end), so abutting
rects are float-exact and ``validate_plan``'s 0.05 m^2 overlap gate has
nothing to catch. The corner belongs to the tower (strips.py's law); a range
runs exactly the court's extent between two corner blocks.

Roles:

* the GATE range is always the south one (the grounds law: the gate opens
  south) — porter, guard, gaol, barracks and lodging cells either side of the
  passage;
* the HALL range is the north one (p 0.6) or the west one; its LOW end is the
  end that meets the service range, and the screens passage stands there;
* the SERVICE range takes the side adjacent to that low end, so the kitchen
  is one door from the servery through the service stair;
* the LODGING range takes what is left, and carries the long gallery on z1.

Two diagonally opposite corners (NW and SE, before the mirror) are stacked
stair towers: NW is the service stair — it alone reaches the undercroft — and
SE is the gate stair, which carries the wall-walk. The two free corners take
the chapel tower (chapel at z0, an oratory over it) and either a muniment
tower or a plain lodging tower, rolled.

ROLLS, in this order, off the single rng ``assemble`` seeds. Every one is
drawn unconditionally and before any branch, so a change of shape never
shifts the stream underneath a later roll:

  1  s_pref                2 | 2 | 3   storey preference (band (2, 3))
  2  hall_north            p 0.60      else the hall takes the west range
  3  d_gate d_hall d_lodging d_service range depths, 7-8 m
  4  mirror                p 0.50      consumed by assemble, never here
  5  chapel_ne             p 0.50      chapel tower NE, else SW
  6  muniment              p 0.60      the other free corner, else a lodging tower
  7  optional rooms        weights     sorted keys, one draw each
  8  kitchen court         p 0.55 at s_pref 2, plus its length and three depths
  9  long-gallery depth, court slack
 10  style                 tint, moat, tower shape, quirks

THE STOREY TRADE. ``s_pref`` is honoured by trading against the footprint, not
by dividing the area: the great hall (>= 150 m^2), the state run on z1 and the
court are indivisible, so they set the floor. At s_pref 2 the chamber demand
must fit on ONE upper floor, so the court grows and the kitchen court can be
carved; at s_pref 3 a second chamber floor (z2) takes half the demand, the
slack roll is smaller, and the court comes out visibly tighter. The waiver
below is the other half of that trade.

WAIVES. ``battlements`` is waived when s_pref is 3, and only then: a
three-storey courtyard house has traded its wall-walk for the height of its
ranges — the ranges themselves are the defence, and a fourth level of stair
tower over them is a keep, not this archetype. At s_pref 2 the walk is built
over the gate range as "South Walk" and reached from the gate stair tower.
"""
from __future__ import annotations

import random

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

from . import geometry as G
from . import tower_rooms
from .strips import (GALLERY_DEPTH, GRAMMAR_MIN_W, LODGING_AREA, SMALL_KINDS,
                     SMALL_MIN_W, slice_run, state_area)
from .strips import state_run as _state_run

BAND = (2, 3)
COURT_MIN = 26.0
COURT_MIN_T2 = 20.0       # (PLAN_CT2 P1) a tier-2 lord's household needs a smaller court
COURT_MAX = 40.0          # the nav cap: assemble.audit fails a court over 40 m
HALL_MIN_AREA = 150.0     # F_min at tier 3 — the one room no storey roll may shrink
TOWER_MAX = 9.0           # a corner block deeper than this is split, tower + rooms
KC_MAX = 14.0             # the service court, a side

# Weighted extras. The catalog carries tier-3 weights for most of these; the
# bake/brew/wash houses are catalog-essential only from tier 4, and a
# courtyard house of this size wants them as DRAWN texture, so the archetype
# carries its own weights for those three and defers to the catalog elsewhere.
DEFAULT_OPTIONAL = {
    "still_room": 0.5, "dairy": 0.7, "bakehouse": 0.55, "brewhouse": 0.5,
    "laundry": 0.5, "servants_hall": 0.5, "steward_room": 0.6,
    "smithy": 0.5, "stables": 0.45, "kennels": 0.35,
    "withdrawing_chamber": 0.5, "treasury": 0.4, "muniment_room": 0.4,
    "study": 0.4, "oratory": 0.5, "well_chamber": 0.6,
}
# Plain stores fill a service range's back strip when the drawn rooms run out:
# a range with a void in it reads as a ruin, and 18d9f22's lesson is that a
# room nobody counted is a room nobody builds.
STORE_POOL = (
    ("scullery", "Scullery", "larder", 4.0),
    ("wood_store", "Wood Store", "larder", 4.5),
    ("salting_house", "Salting House", "larder", 4.5),
    ("chandlery", "Chandlery", "larder", 4.5),
    ("fish_house", "Fish House", "larder", 4.5),
    ("poultry_house", "Poultry House", "larder", 4.5),
    ("dry_store", "Dry Store", "larder", 4.5),
    ("coal_house", "Coal House", "larder", 4.5),
    ("wax_house", "Wax House", "larder", 4.5),
    ("laundry", "Laundry", "laundry", 4.0),
    ("bakehouse", "Bakehouse", "bakehouse", 4.6),
    ("brewhouse", "Brewhouse", "brewhouse", 4.6),
    ("dairy", "Dairy", "dairy", 3.8),
    ("still_room", "Still Room", "still_room", 3.4),
)
STORE_NAMES = tuple(item[1] for item in STORE_POOL if item[2] == "larder")

_SERVICE_FIXED = ("kitchen", "buttery", "pantry", "larder", "counting")


def _optional_weights(tier: int) -> dict[str, float]:
    try:
        from .catalog import OPTIONAL_WEIGHTS_BY_TIER
        w = {k: v for k, v in OPTIONAL_WEIGHTS_BY_TIER.get(tier, {}).items()
             if k in DEFAULT_OPTIONAL}
        return {**DEFAULT_OPTIONAL, **w}
    except Exception:
        return dict(DEFAULT_OPTIONAL)


class _Side:
    """One side of the quadrangle in (u, v): u runs along the range, v is the
    depth measured from the OUTER face inward, so v=0 is the curtain and
    v=depth is the court face on every side alike."""

    __slots__ = ("key", "horiz", "out", "sign", "depth", "u0", "u1")

    def __init__(self, key, horiz, out, sign, depth, u0, u1):
        self.key, self.horiz, self.out, self.sign = key, horiz, out, sign
        self.depth, self.u0, self.u1 = depth, u0, u1

    def rect(self, u0, u1, v0, v1):
        a = self.out + self.sign * v0
        b = self.out + self.sign * v1
        lo, hi = (a, b) if a <= b else (b, a)
        if self.horiz:
            return (u0, lo, u1, hi)
        return (lo, u0, hi, u1)

    @property
    def run(self) -> float:
        return self.u1 - self.u0


def solve(fort_id: str, manifest: dict, names: dict, rng: random.Random,
          seed: int, faith_id=None) -> dict:
    """Return a plan dict in this archetype's own local frame, un-mirrored;
    ``assemble.finish`` mirrors, centres and stamps the edges."""
    from db.castle_plan import (GROUNDS_SIZE_BY_TIER, GUEST_THEMES, PLAN_VERSION,
                                _Draft, _chamber_name, _chamber_reqs, _first_name,
                                _room_role, _shared_lodging_name)

    tier = int(manifest["tier"])
    arch_tier = min(tier, 3)
    lord_req, chambers, dorms, garrison_req = _chamber_reqs(manifest)
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    family = [c for c in chambers if c["kind"] == "canopy_chamber"]
    lodgings = [c for c in chambers if c["kind"] == "lodging_chamber"]
    guests = [c for c in chambers if c["kind"] == "guest_chamber"]
    strays = [c for c in chambers if c["kind"] not in
              ("officer_chamber", "canopy_chamber", "lodging_chamber", "guest_chamber")]
    dorms = list(dorms)
    if not dorms:
        # servant_dorm is essential at this tier: a household that sleeps on
        # pallets still gets the dormitory, reserved and empty.
        dorms = [{"kind": "servant_dorm", "label": "Servants' Dormitory",
                  "owners": [], "beds": [["Cot", 4]], "near": "kitchen", "z": None}]
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = max(2, (len(garrison) + 1) // 2)

    # ---- rolls, in the documented order ------------------------------------
    s_pref = rng.choice((2, 2, 3))
    if tier <= 2:
        # (PLAN_CT2 P1) a tier-2 lord drawing this tier-3 design: the draw above is still made (the stream is
        # unchanged), but a Count's household does not fill a third storey: it would be reserved guest chambers
        s_pref = 2
    hall_north = rng.random() < 0.6
    d_gate = round(rng.uniform(7.0, 8.0), 2)
    d_hall = round(rng.uniform(7.2, 8.0), 2)
    d_lodg = round(rng.uniform(7.6, 8.0), 2)
    d_svc_plain = round(rng.uniform(7.0, 8.0), 2)
    mirror = rng.random() < 0.5
    chapel_ne = rng.random() < 0.5
    muniment = rng.random() < 0.6
    weights = _optional_weights(tier)
    opt = {k: rng.random() < weights[k] for k in sorted(weights)}
    want_kc = rng.random() < 0.55 and s_pref == 2
    kc_len = round(rng.uniform(8.5, KC_MAX), 2)
    kc_gap = round(rng.uniform(7.0, 10.5), 2)
    kc_out = round(rng.uniform(4.6, 6.0), 2)
    kc_in = round(rng.uniform(6.6, 7.6), 2)
    lg_d = round(rng.uniform(3.4, 4.2), 2)
    slack = rng.uniform(1.0, 7.0) if s_pref == 2 else rng.uniform(0.0, 2.2)
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88), (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.55,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.22), ("relic_chapel", 0.22))
                   if rng.random() < p],
        "faith": faith_id,
    }

    # ---- topology ----------------------------------------------------------
    # Both topologies put the hall's low end at the NW corner, so the service
    # stair (NW) and the gate stair (SE) are always the diagonal pair.
    if hall_north:
        role = {"S": "gate", "N": "hall", "W": "service", "E": "lodging"}
    else:
        role = {"S": "gate", "W": "hall", "N": "service", "E": "lodging"}
    side_of = {v: k for k, v in role.items()}
    depth_of = {"gate": d_gate, "hall": d_hall, "lodging": d_lodg,
                "service": d_svc_plain}
    svc_side = side_of["service"]

    # The kitchen court deepens the service range: an outer strip of stores, the
    # little court, and the court-facing strip of kitchen rooms wrapping it.
    kc = bool(want_kc)
    d_service = kc_out + kc_gap + kc_in if kc else d_svc_plain
    depth_of["service"] = d_service

    d_side = {s: depth_of[role[s]] for s in ("N", "S", "E", "W")}

    # ---- sizing: the court grows until the indivisible rooms and the roster fit
    hall_fixed = 3.4 + 2.4                      # servery + screens passage
    # THE STATE ROOMS ARE SIZED BY TIER (strips.STATE_ROOM_AREA): the
    # council was a flat 9 m of run and the war room 6 at every tier, so a
    # tier-3 council came out at 50 m^2 and the war room at 33 — smaller
    # than the guest chambers beside them. The court grows for them.
    _d_state = d_side[side_of["hall"]] - GALLERY_DEPTH
    w_council = round(max(9.0, _state_run("council", tier, _d_state, LODGING_AREA)), 2)
    w_war = round(max(6.0, _state_run("war_room", tier, _d_state, LODGING_AREA)), 2)
    w_withdraw = round(max(4.0, _state_run("withdrawing_chamber", tier, _d_state,
                                           LODGING_AREA)), 2)
    state_base = w_council + w_war + 6.4 + 1.9   # council, war room, solar, garderobe
    # The gaol is laid long enough for its cell block (cells.py cuts it into
    # a passage and cells after the archetype; geometry only, no rng draw).
    from . import cells as _cells
    gaol_w = round(max(3.0, _cells.block_run(_cells.CELLS_BY_ARCH["courtyard_house"],
                                             d_gate)), 2)
    gate_fixed = 6.2 + 3.4 + 4.3 + 3.6 + gaol_w  # barracks porter gate guard gaol
    svc_fixed = 5.4 + 3.0 + 3.0 + 2.8 + 3.0     # kitchen buttery pantry larder counting

    chamber_run = sum(CHAMBER_PREF_W.get(c["kind"], 3.4)
                      for c in family + officers + lodgings + guests + strays)
    chamber_run += sum(CHAMBER_PREF_W["servant_dorm"] for _ in dorms)

    def capacity(c: float) -> float:
        """Chamber run metres this court size offers (z0 cells + the upper
        floors), all four ranges counted at the court's own length."""
        floors = 2 if s_pref == 3 else 1        # z1, and z2 when three storeys
        upper = c * (3 + floors - 1) + max(0.0, c - state_base - 3.0)
        if s_pref == 3:
            upper += c                          # the hall range's own z2 floor
        cells = max(0.0, c - gate_fixed) + max(0.0, c - 4.2 - 8.0)
        return upper + cells

    need = max(COURT_MIN_T2 if tier <= 2 else COURT_MIN,
               state_area("great_hall", tier, LODGING_AREA) / d_side[side_of["hall"]] + hall_fixed,
               state_base + 3.0, gate_fixed + 3.8, svc_fixed + 2.6)
    if kc:
        need = max(need, kc_len + 9.0)          # the two arms wrapping the court
    court = min(COURT_MAX, need + slack)
    while court < COURT_MAX - 1e-6 and capacity(court) < chamber_run:
        court = min(COURT_MAX, court + 1.0)
    court = round(court, 2)

    # the withdrawing chamber is drawn only when the state range has the run
    # for it AFTER sizing — at three storeys the court is tight and it is the
    # first thing a smaller house does without
    withdrawing = opt["withdrawing_chamber"] and court >= state_base + w_withdraw + 3.0
    state_run = state_base + (w_withdraw if withdrawing else 0.0)

    # ---- the frame ---------------------------------------------------------
    W = court + d_side["W"] + d_side["E"]
    L = court + d_side["S"] + d_side["N"]
    x_w_out, y_s_out = -W / 2.0, -L / 2.0
    x_e_out, y_n_out = W / 2.0, L / 2.0
    x_w_in = x_w_out + d_side["W"]
    x_e_in = x_e_out - d_side["E"]
    y_s_in = y_s_out + d_side["S"]
    y_n_in = y_n_out - d_side["N"]
    court_rect = [x_w_in, y_s_in, x_e_in, y_n_in]

    sides = {
        "S": _Side("S", True, y_s_out, +1, d_side["S"], x_w_in, x_e_in),
        "N": _Side("N", True, y_n_out, -1, d_side["N"], x_w_in, x_e_in),
        "W": _Side("W", False, x_w_out, +1, d_side["W"], y_s_in, y_n_in),
        "E": _Side("E", False, x_e_out, -1, d_side["E"], y_s_in, y_n_in),
    }
    gate, hall, svc, lodg = (sides[side_of[r]] for r in
                             ("gate", "hall", "service", "lodging"))

    # Which end of a range is its LOW end (the one meeting the service range).
    # The hall's low end is always the NW corner; u increases east on N/S and
    # north on W/E, so on the north range the low end is u0 and on the west
    # range it is u1.
    hall_low_at_u0 = hall.key == "N"

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    # ---- corner blocks -----------------------------------------------------
    # Only one side of the quadrangle is ever deep, so a block's leftover (if
    # any) is a single rect, never an L.
    def block(xs: str, ys: str) -> tuple[tuple, tuple | None]:
        x_out = x_w_out if xs == "W" else x_e_out
        x_in = x_w_in if xs == "W" else x_e_in
        y_out = y_s_out if ys == "S" else y_n_out
        y_in = y_s_in if ys == "S" else y_n_in
        dx, dy = abs(x_in - x_out), abs(y_in - y_out)
        sx = 1.0 if x_in > x_out else -1.0
        sy = 1.0 if y_in > y_out else -1.0
        tx = min(dx, TOWER_MAX if not (kc and side_of["service"] == xs) else kc_in)
        ty = min(dy, TOWER_MAX if not (kc and side_of["service"] == ys) else kc_in)
        tx1, tx2 = sorted((x_in, x_in - sx * tx))
        ty1, ty2 = sorted((y_in, y_in - sy * ty))
        tower = (tx1, ty1, tx2, ty2)
        left = None
        if dx - tx > 0.05:
            lx1, lx2 = sorted((x_out, x_in - sx * tx))
            left = (lx1, min(y_out, y_in), lx2, max(y_out, y_in))
        elif dy - ty > 0.05:
            ly1, ly2 = sorted((y_out, y_in - sy * ty))
            left = (min(x_out, x_in), ly1, max(x_out, x_in), ly2)
        return tower, left

    corners = {c: block(c[1], c[0]) for c in ("NW", "NE", "SW", "SE")}
    corner_shapes = {}
    if style["tower_shape"] == "round":
        drum_apothem = round(rng.uniform(0.7, 0.9) * d_hall, 2)
        for c, (t, l) in corners.items():
            if l is None:
                corner_shapes[c] = G.corner_drum(t, c, drum_apothem)
    stair_keys = {"NW": "stair_svc", "SE": "stair_gate"}
    free = ["NE", "SW"]
    chapel_corner = "NE" if chapel_ne else "SW"
    other_corner = "SW" if chapel_ne else "NE"

    # ---- the courts --------------------------------------------------------
    d.room("courtyard", "Courtyard", 0, tuple(court_rect), "courtyard", "none", fancy=1)
    courts = [list(court_rect)]

    def court_door(key):
        d.door("courtyard", key)

    # ---- z0 · the gate range ----------------------------------------------
    gmid = (gate.u0 + gate.u1) / 2.0
    gate_w = round(rng.uniform(4.0, 4.8), 2)
    g0, g1 = gmid - gate_w / 2.0, gmid + gate_w / 2.0
    d.room("gate_passage", "Gate Passage", 0, gate.rect(g0, g1, 0.0, gate.depth),
           "gate_passage", "none")
    # west of the passage: the barracks at the far end, then cells, then the porter
    porter_w = 3.4
    d.room("porter_lodge", "Porter's Lodge", 0,
           gate.rect(g0 - porter_w, g0, 0.0, gate.depth), "porter_lodge", "court")
    d.room("barracks", "Barracks", 0,
           gate.rect(gate.u0, gate.u0 + 6.2, 0.0, gate.depth), "barracks", "court",
           beds=[("Bunk Bed", max(1, bunks - 6))], owners=garrison[12:], privacy=1)
    # east of the passage: guard room, gaol, then cells to the corner
    d.room("guard_room", "Guard Room", 0, gate.rect(g1, g1 + 3.6, 0.0, gate.depth),
           "guard_room", "court", beds=[("Bunk Bed", min(bunks, 6))],
           owners=garrison[:12], privacy=1)
    d.room("gaol", "Gaol", 0, gate.rect(g1 + 3.6, g1 + 3.6 + gaol_w, 0.0, gate.depth),
           "gaol", "none", privacy=2)
    for k in ("gate_passage", "porter_lodge", "barracks", "guard_room"):
        court_door(k)
    d.door("gate_passage", "porter_lodge")
    d.door("gate_passage", "guard_room")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    def cells(side, u_from, u_to, v0, v1, prefix, reqs, z=0, door_to="courtyard"):
        """Shared ground-floor lodgings, two retainers to a chamber, each with
        its own door onto the court. Whatever the roster does not fill becomes
        a reserved guest chamber — a range with a void in it is not a plan."""
        depth = abs(v1 - v0)
        min_w = max(3.8, round(depth * 0.55 + 0.06, 2))
        max_w = round(depth / 0.55 - 0.1, 2)
        pref_w = max(min_w, 4.6)
        L = u_to - u_from
        if L < min_w:
            return 0
        n_cells = max(1, int(round(L / pref_w)))
        while n_cells > 1 and L / n_cells < min_w:
            n_cells -= 1
        while L / n_cells > max_w:
            n_cells += 1
        step = L / n_cells
        for n in range(n_cells):
            cur = u_from + n * step
            wdt = step
            cur_end = u_to if n == n_cells - 1 else cur + wdt
            pair = []
            if reqs:
                pair.append(reqs.pop(0))
                if reqs and wdt >= 5.0:
                    pair.append(reqs.pop(0))
            key = f"{prefix}{n}"
            beds, owners, cradles = [], [], 0
            for rq in pair:
                beds.extend(tuple(b) for b in rq["beds"])
                owners.extend(rq["owners"])
                cradles += int(rq.get("cradles", 0) or 0)
            if pair:
                name = _shared_lodging_name(pair, names)
            else:
                theme = themes[theme_i[0] % len(themes)]
                theme_i[0] += 1
                name = f"The {theme} Room"
                beds, owners = [("Bed", 1)], []
            d.room(key, name, z, side.rect(cur, cur_end, v0, v1), "lodging",
                   "court", beds=beds, owners=owners, privacy=2, cradles=cradles,
                   reserved=not pair)
            d.door(door_to, key)
        return n_cells

    cells(gate, gate.u0 + 6.2, g0 - porter_w, 0.0, gate.depth, "gate_lodge_w", lodgings)
    cells(gate, g1 + 3.6 + gaol_w, gate.u1, 0.0, gate.depth, "gate_lodge_e", lodgings)

    # ---- z0 · the hall range ----------------------------------------------
    servery_w, screens_w = 3.4, 2.4
    if hall_low_at_u0:
        s_u0, s_u1 = hall.u0, hall.u0 + servery_w
        c_u0, c_u1 = s_u1, s_u1 + screens_w
        h_u0, h_u1 = c_u1, hall.u1
    else:
        s_u1, s_u0 = hall.u1, hall.u1 - servery_w
        c_u1, c_u0 = s_u0, s_u0 - screens_w
        h_u1, h_u0 = c_u0, hall.u0
    d.room("servery", "Servery", 0, hall.rect(s_u0, s_u1, 0.0, hall.depth),
           "servery", "court")
    d.room("screens", "Screens Passage", 0, hall.rect(c_u0, c_u1, 0.0, hall.depth),
           "mural_passage", "none")
    d.room("great_hall", "Great Hall", 0, hall.rect(h_u0, h_u1, 0.0, hall.depth),
           "great_hall", "both", fancy=2)
    d.door("great_hall", "screens")
    d.door("screens", "servery")
    court_door("screens")          # the hall's door onto the court IS the screens
    court_door("servery")

    # ---- z0 · the service range -------------------------------------------
    # The kitchen stands at the hall end, one door from the servery through the
    # service stair tower; the counting house at the gate end.
    hall_end_at_u1 = svc.key in ("W", "E")

    svc_rooms = [("kitchen", "Kitchen", "kitchen", 6.4),
                 ("buttery", "Buttery", "buttery", 3.6),
                 ("pantry", "Pantry", "pantry", 3.6),
                 ("larder", "Larder", "larder", 3.2)]
    smalls = []
    for key, name, want in (("still_room", "Still Room", 3.4),
                            ("dairy", "Dairy", 3.8),
                            ("bakehouse", "Bakehouse", 4.6),
                            ("brewhouse", "Brewhouse", 4.6),
                            ("laundry", "Laundry", 4.0)):
        if opt[key]:
            smalls.append((key, name, key, want))
    tail = []
    n_pallets = sum(int(p.get("count", 0)) for p in manifest.get("pallets", []))
    if opt["servants_hall"] or n_pallets >= 6:
        tail.append(("servants_hall", "Servants' Hall", "servants_hall", 7.0))
    if opt["steward_room"]:
        tail.append(("steward_room", "Steward's Room", "steward_room", 3.6))
    tail.append(("counting", "Counting House", "counting", 3.8))

    svc_keys: list[str] = []

    def lay_service_strip(u_from, u_to, v0, v1, want_rooms, door_to, reverse=False):
        """Slice a service strip; drop OPTIONAL rooms off the tail until the
        run seats what is left at CHAMBER_MIN_W (slice_run says None, it never
        truncates silently)."""
        items = list(want_rooms)
        spans = slice_run((u_from, u_to), [it[3] for it in items], CHAMBER_MIN_W)
        def _ok_spans(its, sps):
            if sps is None:
                return False
            for it, (a, b) in zip(its, sps):
                fl = SMALL_MIN_W if it[2] in SMALL_KINDS else GRAMMAR_MIN_W
                if (b - a) < fl - 1e-6:
                    return False
            return True

        while not _ok_spans(items, spans) and any(it[0] not in _SERVICE_FIXED for it in items):
            i = max(i for i, it in enumerate(items) if it[0] not in _SERVICE_FIXED)
            items.pop(i)
            spans = slice_run((u_from, u_to), [it[3] for it in items], CHAMBER_MIN_W)
        if spans is None:
            raise ValueError("service range too short for its essential rooms")
        placed = []
        ordered = list(zip(items, spans))
        if reverse:
            ordered = list(zip(items, list(reversed(spans))))
        for (key, name, kind, _), (a, b) in ordered:
            if reverse:
                a, b = b - (b - a), b
            d.room(key, name, 0, svc.rect(a, b, v0, v1), kind, "court")
            d.door(door_to, key)
            placed.append(key)
        return placed

    def ordered_for_run(items):
        """Lay from the HALL end of the service range: u increases away from
        the hall when the hall is on the north (service range W or E runs
        south->north, hall at u1), so the list reverses."""
        return list(reversed(items)) if hall_end_at_u1 else list(items)

    if not kc:
        want = ordered_for_run(svc_rooms + smalls + tail)
        svc_keys = lay_service_strip(svc.u0, svc.u1, 0.0, svc.depth, want, "courtyard")
    else:
        # inner strip (fronts the great court), the little court, outer strip
        v_in0, v_in1 = kc_out + kc_gap, svc.depth
        v_mid0, v_mid1 = kc_out, kc_out + kc_gap
        arm = (svc.run - kc_len) / 2.0
        kcu0, kcu1 = svc.u0 + arm, svc.u1 - arm
        kc_rect = svc.rect(kcu0, kcu1, v_mid0, v_mid1)
        d.room("service_court", "Service Court", 0, kc_rect, "kitchen_court", "none")
        courts.append(list(kc_rect))
        inner = ordered_for_run(svc_rooms + tail)
        svc_keys = lay_service_strip(svc.u0, svc.u1, v_in0, v_in1, inner, "courtyard")
        for k in svc_keys:
            pt = _span(d, k, "service_court")
            if pt:
                d.door("service_court", k)

        used_svc_names = {r["name"] for r in d.rooms}
        for it in inner:
            used_svc_names.add(it[1])

        # the arms wrap the little court; the back strip carries the stores
        arm_items = [it for it in smalls if it[1] not in used_svc_names]
        for it in arm_items:
            used_svc_names.add(it[1])
        for cand in STORE_POOL:
            if len(arm_items) >= 2:
                break
            if cand[1] not in used_svc_names:
                arm_items.append(cand)
                used_svc_names.add(cand[1])

        a_lo, a_hi = arm_items[0], arm_items[1]
        k_lo = f"{a_lo[0]}_arm_lo" if a_lo[0] not in opt or not opt[a_lo[0]] else a_lo[0]
        k_hi = f"{a_hi[0]}_arm_hi" if a_hi[0] not in opt or not opt[a_hi[0]] else a_hi[0]
        for k, (u_a, u_b), (key, name, kind, _) in (
                (k_lo, (svc.u0, kcu0), a_lo), (k_hi, (kcu1, svc.u1), a_hi)):
            d.room(k, name, 0, svc.rect(u_a, u_b, v_mid0, v_mid1), kind, "court")
            d.door("service_court", k)
            svc_keys.append(k)

        back = list(arm_items[2:])
        n_back = max(1, int(round(svc.run / 6.0)))
        for cand in STORE_POOL:
            if len(back) >= n_back:
                break
            if cand[1] not in used_svc_names:
                back.append(cand)
                used_svc_names.add(cand[1])

        spans = slice_run((svc.u0, svc.u1), [b[3] for b in back], CHAMBER_MIN_W)
        for (key, name, kind, _), (a, b) in zip(back, spans):
            k = f"back_{len(svc_keys)}"
            d.room(k, name, 0, svc.rect(a, b, 0.0, kc_out), kind, "court")
            svc_keys.append(k)
            pt = _span(d, k, "service_court")
            if pt:
                d.door("service_court", k)
        # chain the back strip so every store is reachable even where the
        # little court does not front it
        backs = [k for k in svc_keys if k.startswith("back_")]
        for a, b in zip(backs, backs[1:]):
            d.door(a, b)
        d.door(backs[0], k_lo)
        d.door(backs[-1], k_hi)

    # ---- z0 · the lodging range -------------------------------------------
    lodg_fixed = [("wardrobe", "Wardrobe", "wardrobe", 4.4)]
    if opt["stables"]:
        lodg_fixed.append(("stables", "Stables", "stables", 6.5))
    if opt["smithy"]:
        lodg_fixed.append(("smithy", "Smithy", "smithy", 5.0))
    if opt["kennels"]:
        lodg_fixed.append(("kennels", "Kennels", "kennels", 4.0))
    cur = lodg.u0
    for key, name, kind, want in lodg_fixed:
        if lodg.u1 - cur < want + 3.6:
            break
        d.room(key, name, 0, lodg.rect(cur, cur + want, 0.0, lodg.depth), kind, "court")
        court_door(key)
        cur += want
    cells(lodg, cur, lodg.u1, 0.0, lodg.depth, "lodge", lodgings)

    # ---- corner towers, z0 -------------------------------------------------
    def corner_rooms(corner, key, name, kind, z, *, privacy=0, fancy=0,
                     left_items=()):
        tower, left = corners[corner]
        if style["tower_shape"] == "round" and corner in corner_shapes:
            poly, rect, _ = corner_shapes[corner]
            r = d.room(key, name, z, rect, kind, "outer", privacy=privacy, fancy=fancy)
            r["poly"] = poly
        else:
            d.room(key, name, z, tower, kind, "outer", privacy=privacy, fancy=fancy)
        out = [key]
        if left is not None and z == 0:
            # the deep service side: the block's leftover is service ground,
            # sliced into real rooms rather than left as one barn
            x1, y1, x2, y2 = left
            horiz = (x2 - x1) >= (y2 - y1)
            span = (x1, x2) if horiz else (y1, y2)
            n = max(1, int(round((span[1] - span[0]) / 6.5)))
            items = [it for it in left_items if it[1] not in used_svc_names]
            for it in items:
                used_svc_names.add(it[1])
            for cand in STORE_POOL:
                if len(items) >= n:
                    break
                if cand[1] not in used_svc_names:
                    items.append((cand[0], cand[1], cand[2]))
                    used_svc_names.add(cand[1])
            spans = slice_run(span, [6.5] * len(items), CHAMBER_MIN_W) if items else None
            if spans:
                if horiz:
                    if abs(tower[0] - x2) < 0.05:
                        spans = list(reversed(spans))
                else:
                    if abs(tower[1] - y2) < 0.05:
                        spans = list(reversed(spans))
                prev = key
                for i, (a, b) in enumerate(spans):
                    rk = f"{corner.lower()}_left{i}"
                    rect = (a, y1, b, y2) if horiz else (x1, a, x2, b)
                    d.room(rk, items[i][1], 0, rect, items[i][2], "outer")
                    d.door(prev, rk)
                    prev = rk
                    out.append(rk)
        return out

    top_z = 2 if (s_pref == 3 or True) else 1     # z2 exists either way
    chapel_name = "Chapel"
    used_svc_names = set(used_svc_names) if 'used_svc_names' in locals() else {r["name"] for r in d.rooms}
    corner_rooms("NW", "stair_svc_0", "The Great Stair", "stairs", 0)
    corner_rooms("SE", "stair_gate_0", "Gate Stair", "stairs", 0)
    left_pool = [("bakehouse", "Bakehouse", "bakehouse"),
                 ("brewhouse", "Brewhouse", "brewhouse"),
                 ("laundry", "Laundry", "laundry")]
    left_pool = [it for it in left_pool if not opt[it[0]] and it[1] not in used_svc_names]
    corner_rooms(chapel_corner, "chapel", chapel_name, "chapel", 0, fancy=1,
                 left_items=left_pool)
    if muniment:
        other_key, other_name, other_kind = "muniment", "Muniment Room", "muniment_room"
        if opt["treasury"]:
            other_key, other_name, other_kind = "treasury", "Treasury", "treasury"
    else:
        other_key, other_name, other_kind = "tower_lodging", "Tower Lodging", "lodging"
    corner_rooms(other_corner, other_key, other_name, other_kind, 0,
                 privacy=3 if muniment else 2, left_items=left_pool[1:])

    # every corner room doors to the two range rooms it abuts
    _link_corners(d, corners, locked={other_key: muniment})

    # ---- z -1 · the undercroft under the hall range ------------------------
    if style["tower_shape"] == "round" and "NW" in corner_shapes:
        poly_nw, rect_nw, _ = corner_shapes["NW"]
        r = d.room("stair_svc_-1", "The Great Stair", -1, rect_nw, "stairs", "none")
        r["poly"] = poly_nw
    else:
        tower_nw = corners["NW"][0]
        d.room("stair_svc_-1", "The Great Stair", -1, tower_nw, "stairs", "none")
    # THE UNDERCROFT RUNS THE WHOLE LENGTH OF THE HALL. It used to be a
    # 17 m window cut out of the hall range and halved with the wine cellar,
    # so most of the great hall stood over bare ground. Now the wine cellar
    # and a store take the bays at the STAIR's end (the servery end of the
    # range) and the one vaulted space takes everything beyond them.
    w_wine = 3.4
    w_store = 3.0 if (hall.u1 - hall.u0) >= 18.0 else 0.0
    if (hall.u1 - hall.u0) - w_wine - w_store < 6.0:
        w_store = 0.0
    if hall_low_at_u0:
        wc = (hall.u0, hall.u0 + w_wine)
        sc = (wc[1], wc[1] + w_store)
        uc = ((sc[1] if w_store else wc[1]), hall.u1)
    else:
        wc = (hall.u1 - w_wine, hall.u1)
        sc = (wc[0] - w_store, wc[0])
        uc = (hall.u0, (sc[0] if w_store else wc[0]))
    d.room("wine_cellar", "Wine Cellar", -1,
           hall.rect(wc[0], wc[1], 0.0, hall.depth), "wine_cellar", "none")
    d.room("undercroft", "Undercroft", -1,
           hall.rect(uc[0], uc[1], 0.0, hall.depth), "undercroft", "none")
    if w_store:
        d.room("cellar_store", "The Cellar Store", -1,
               hall.rect(sc[0], sc[1], 0.0, hall.depth), "undercroft", "none")
        d.door("wine_cellar", "cellar_store")
        d.door("cellar_store", "undercroft")
    else:
        d.door("wine_cellar", "undercroft")
    d.door("stair_svc_-1", "wine_cellar")
    d.stairs.append(["stair_svc_-1", "stair_svc_0"])

    # ---- upper storeys -----------------------------------------------------
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"

    queue_hall = list(family) + list(strays)
    queue_svc = list(dorms) + list(officers)
    queue_lodg = list(guests)
    queue_gate = list(lodgings)          # whatever the z0 cells could not seat
    spare: list[dict] = []

    def filler():
        return {"kind": "guest_chamber", "label": None, "owners": [],
                "beds": [["Bed", 1]], "near": "lodging_range", "z": None}

    def deal(z, side, u_from, u_to, v0, v1, prefix, queue, gallery, fill=True):
        cur, n = u_from, 0
        while True:
            remain = u_to - cur
            if not queue and not fill:
                break
            req = queue[0] if queue else filler()
            want = CHAMBER_PREF_W.get(req["kind"], 3.4)
            if remain < max(GRAMMAR_MIN_W, want * 0.6):
                break
            depth = abs(v1 - v0)
            max_w = round(depth / 0.55 - 0.1, 2) if depth > 0 else 999.0
            wdt = min(want, remain)
            if remain - wdt < GRAMMAR_MIN_W:
                if remain > max_w and remain >= 2 * GRAMMAR_MIN_W:
                    wdt = round(remain / 2.0, 2)
                else:
                    wdt = remain
            key = f"{prefix}{n}"
            d.room(key, _chamber_name(req, names, themes, theme_i), z,
                   side.rect(cur, cur + wdt, v0, v1), _room_role(req["kind"]),
                   "outer", beds=[tuple(b) for b in req["beds"]],
                   owners=req["owners"], cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=3 if req["kind"] == "canopy_chamber" else 2,
                   fancy=2 if req["kind"] == "canopy_chamber" else 0)
            d.door(gallery, key)
            if queue:
                queue.pop(0)
            cur += wdt
            n += 1
        return n

    gal_names = {"N": "North Gallery", "S": "South Gallery",
                 "E": "East Gallery", "W": "West Gallery"}
    corner_of = {("N", "W"): "NW", ("N", "E"): "NE", ("S", "W"): "SW", ("S", "E"): "SE"}

    def touching(side_key):
        if side_key in ("N", "S"):
            return [corner_of[(side_key, "W")], corner_of[(side_key, "E")]]
        return [corner_of[("S", side_key)], corner_of[("N", side_key)]]

    tower_key_at = {"NW": "stair_svc", "SE": "stair_gate",
                    chapel_corner: "chapel_up", other_corner: "tower_up"}

    def _link_upper_towers_for_z(z, side_galleries):
        for side, gk in side_galleries:
            for c in touching(side.key):
                tk = f"{tower_key_at[c]}_{z}"
                if tk not in d.by_key:
                    continue
                t_room = d.by_key[tk]
                g_room = d.by_key[gk]
                if G.has_shape(t_room) or G.has_shape(g_room):
                    pt = G.shared_segment_point(t_room, g_room, min_span=0.9)
                else:
                    pt = G.door_point(t_room["rect"], g_room["rect"], min_span=0.9)
                if pt:
                    if not any((dd["a"] == gk and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == gk) for dd in d.doors):
                        d.door(gk, tk)
                    continue
                # If gallery doesn't touch, find a chamber in this range (doored to gk) that touches tk:
                gk_chambers = [dd["b"] if dd["a"] == gk else dd["a"] for dd in d.doors if dd["a"] == gk or dd["b"] == gk]
                linked = False
                for rk in gk_chambers:
                    r = d.by_key.get(rk)
                    if r and r["z"] == z and r["key"] not in (tk, gk):
                        if G.has_shape(t_room) or G.has_shape(r):
                            pt = G.shared_segment_point(t_room, r, min_span=0.9)
                        else:
                            pt = G.door_point(t_room["rect"], r["rect"], min_span=0.9)
                        if pt:
                            if not any((dd["a"] == rk and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == rk) for dd in d.doors):
                                d.door(rk, tk)
                            linked = True
                            break
                if linked:
                    continue
                # Fallback: any chamber on this storey that touches tk
                for r in d.rooms:
                    if r["z"] == z and r["key"] not in (tk, gk) and r["kind"] not in ("stairs", "courtyard", "kitchen_court", "mural_passage"):
                        if G.has_shape(t_room) or G.has_shape(r):
                            pt = G.shared_segment_point(t_room, r, min_span=0.9)
                        else:
                            pt = G.door_point(t_room["rect"], r["rect"], min_span=0.9)
                        if pt:
                            if not any((dd["a"] == r["key"] and dd["b"] == tk) or (dd["a"] == tk and dd["b"] == r["key"]) for dd in d.doors):
                                d.door(r["key"], tk)
                            break

    def gallery_for(z, side, depth_v):
        gk = f"gal_{side.key}{z}"
        d.room(gk, gal_names[side.key], z,
               side.rect(side.u0, side.u1, side.depth - depth_v, side.depth),
               "mural_passage", "court")
        return gk

    max_z = 2 if s_pref == 3 else 1
    for z in range(1, max_z + 1):
        # the towers first, so the galleries have something to door into
        if style["tower_shape"] == "round" and "NW" in corner_shapes:
            poly_nw, rect_nw, _ = corner_shapes["NW"]
            r = d.room(f"stair_svc_{z}", "The Great Stair", z, rect_nw, "stairs", "none")
            r["poly"] = poly_nw
        else:
            d.room(f"stair_svc_{z}", "The Great Stair", z, corners["NW"][0], "stairs", "none")

        if style["tower_shape"] == "round" and "SE" in corner_shapes:
            poly_se, rect_se, _ = corner_shapes["SE"]
            r = d.room(f"stair_gate_{z}", "Gate Stair", z, rect_se, "stairs", "none")
            r["poly"] = poly_se
        else:
            d.room(f"stair_gate_{z}", "Gate Stair", z, corners["SE"][0], "stairs", "none")

        d.stairs.append([f"stair_svc_{z - 1}", f"stair_svc_{z}"])
        d.stairs.append([f"stair_gate_{z - 1}", f"stair_gate_{z}"])
        if z == 1:
            ch_choice = rng.choice(("Oratory", "Vestry"))
            if style["tower_shape"] == "round" and chapel_corner in corner_shapes:
                poly_ch, rect_ch, _ = corner_shapes[chapel_corner]
                r = d.room("chapel_up_1", ch_choice, 1, rect_ch, "oratory", "outer")
                r["poly"] = poly_ch
            else:
                d.room("chapel_up_1", ch_choice, 1, corners[chapel_corner][0], "oratory", "outer")

            up_name = "Muniment Loft" if muniment else "Tower Chamber"
            if style["tower_shape"] == "round" and other_corner in corner_shapes:
                poly_ot, rect_ot, _ = corner_shapes[other_corner]
                r = d.room("tower_up_1", up_name, 1, rect_ot,
                           "guest_chamber" if not muniment else "muniment_room", "outer",
                           beds=[("Bed", 1)] if not muniment else (), reserved=not muniment)
                r["poly"] = poly_ot
            else:
                d.room("tower_up_1", up_name, 1, corners[other_corner][0],
                       "guest_chamber" if not muniment else "muniment_room", "outer",
                       beds=[("Bed", 1)] if not muniment else (), reserved=not muniment)

        # -- the hall range: the state floor (z1) or chambers (z2)
        g_hall = gallery_for(z, hall, GALLERY_DEPTH)
        hv0, hv1 = 0.0, hall.depth - GALLERY_DEPTH
        if z == 1:
            lo, hi = hall.u0, hall.u1
            if hall_low_at_u0:
                cu = lo
                d.room("council", "The Council Hall", 1, hall.rect(cu, cu + w_council, hv0, hv1),
                       "council", "outer", fancy=2)
                cu += w_council
                d.room("war_room", "War Room", 1, hall.rect(cu, cu + w_war, hv0, hv1),
                       "war_room", "outer", fancy=1)
                cu += w_war
                hu = hi
                d.room("solar", solar_name, 1, hall.rect(hu - 6.4, hu, hv0, hv1),
                       "family_chamber", "both", beds=lord_beds, owners=lord_owners,
                       privacy=3, fancy=2, cradles=lord_cradles)
                hu -= 6.4
                d.room("garderobe_solar", "Garderobe", 1,
                       hall.rect(hu - 1.9, hu, hv0, hv1), "garderobe", "none")
                hu -= 1.9
                if withdrawing:
                    d.room("withdrawing", "The Withdrawing Chamber", 1,
                           hall.rect(hu - w_withdraw, hu, hv0, hv1), "withdrawing_chamber",
                           "outer", fancy=1)
                    hu -= w_withdraw
                deal(1, hall, cu, hu, hv0, hv1, "hall1_", queue_hall, g_hall)
            else:
                cu = hi
                d.room("council", "The Council Hall", 1, hall.rect(cu - w_council, cu, hv0, hv1),
                       "council", "outer", fancy=2)
                cu -= w_council
                d.room("war_room", "War Room", 1, hall.rect(cu - w_war, cu, hv0, hv1),
                       "war_room", "outer", fancy=1)
                cu -= w_war
                hu = lo
                d.room("solar", solar_name, 1, hall.rect(hu, hu + 6.4, hv0, hv1),
                       "family_chamber", "both", beds=lord_beds, owners=lord_owners,
                       privacy=3, fancy=2, cradles=lord_cradles)
                hu += 6.4
                d.room("garderobe_solar", "Garderobe", 1,
                       hall.rect(hu, hu + 1.9, hv0, hv1), "garderobe", "none")
                hu += 1.9
                if withdrawing:
                    d.room("withdrawing", "The Withdrawing Chamber", 1,
                           hall.rect(hu, hu + w_withdraw, hv0, hv1), "withdrawing_chamber",
                           "outer", fancy=1)
                    hu += w_withdraw
                deal(1, hall, hu, cu, hv0, hv1, "hall1_", queue_hall, g_hall)
            for k in ("council", "war_room", "solar", "garderobe_solar"):
                d.door(g_hall, k)
            if withdrawing:
                d.door(g_hall, "withdrawing")
        else:
            deal(z, hall, hall.u0, hall.u1, hv0, hv1, f"hall{z}_", queue_hall, g_hall)

        # -- the service range: dorms and officers over the kitchen
        s_depth = kc_in if kc else svc.depth
        g_svc = f"gal_{svc.key}{z}"
        d.room(g_svc, gal_names[svc.key], z,
               svc.rect(svc.u0, svc.u1, svc.depth - GALLERY_DEPTH, svc.depth),
               "mural_passage", "court")
        deal(z, svc, svc.u0, svc.u1, svc.depth - s_depth, svc.depth - GALLERY_DEPTH,
             f"svc{z}_", queue_svc, g_svc)

        # -- the lodging range: the long gallery on z1, chambers behind it
        if z == 1:
            d.room("long_gallery", "Long Gallery", 1,
                   lodg.rect(lodg.u0, lodg.u1, lodg.depth - lg_d, lodg.depth),
                   "long_gallery", "both", fancy=2)
            g_lodg = "long_gallery"
            deal(1, lodg, lodg.u0, lodg.u1, 0.0, lodg.depth - lg_d, "lodg1_",
                 queue_lodg, g_lodg)
        else:
            g_lodg = gallery_for(z, lodg, GALLERY_DEPTH)
            deal(z, lodg, lodg.u0, lodg.u1, 0.0, lodg.depth - GALLERY_DEPTH,
                 f"lodg{z}_", queue_lodg, g_lodg)

        # -- the gate range: lodgings and guests off the south gallery
        g_gate = gallery_for(z, gate, GALLERY_DEPTH)
        deal(z, gate, gate.u0, gate.u1, 0.0, gate.depth - GALLERY_DEPTH,
             f"gate{z}_", queue_gate, g_gate)

        _link_upper_towers_for_z(z, [
            (hall, g_hall),
            (svc, g_svc),
            (lodg, g_lodg),
            (gate, g_gate),
        ])

    # ---- the wall-walk -----------------------------------------------------
    waives = []
    if s_pref == 2:
        walk_z = max_z + 1
        if style["tower_shape"] == "round":
            poly_se, rect_se, _ = corner_shapes["SE"]
            r = d.room(f"stair_gate_{walk_z}", "Gate Stair", walk_z, rect_se,
                       "stairs", "none")
            r["poly"] = poly_se
        else:
            d.room(f"stair_gate_{walk_z}", "Gate Stair", walk_z, corners["SE"][0],
                   "stairs", "none")
        d.stairs.append([f"stair_gate_{max_z}", f"stair_gate_{walk_z}"])
        walk_depth = gate.depth if style["tower_shape"] == "round" else 2.6
        d.room("south_walk", "South Walk", walk_z,
               gate.rect(gate.u0, gate.u1, 0.0, walk_depth), "battlements", "none")
        d.door("south_walk", f"stair_gate_{walk_z}")
    else:
        # see the module docstring: three storeys of range ARE the defence here
        waives.append("battlements")

    # ---- the faith, and the quirks ----------------------------------------
    if faith_id:
        try:
            from db import religion_catalog as _cat
            nm = _cat.castle_chapel_name(faith_id)
            if nm:
                d.by_key["chapel"]["name"] = nm
        except Exception:
            pass
    if "haunted_tower" in style["quirks"]:
        d.by_key[other_key]["name"] = "The Haunted Tower"
        if "tower_up_1" in d.by_key:
            d.by_key["tower_up_1"]["name"] = "The Haunted Tower Loft"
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

    # ---- pallets and spill -------------------------------------------------
    hall_keys = {r["key"] for r in d.rooms}
    servants_hall = "servants_hall" if "servants_hall" in hall_keys else None
    for p in manifest.get("pallets", []):
        role_key = p["room_role"]
        target = role_key if role_key in d.by_key else None
        if target is None:
            if role_key in ("kitchen", "buttery", "pantry", "larder", "scullery"):
                target = "kitchen"
            else:
                target = servants_hall or "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
    spilled = []
    for req in queue_hall + queue_svc + queue_gate + queue_lodg + lodgings + spare:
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

    # ---- massing -----------------------------------------------------------
    top = max(r["z"] for r in d.rooms)
    storeys = top + 1
    range_h = 4.4 + 3.4 * (max_z + 1)
    massing = []

    def box(kind, rect, h, roof, shape=None):
        m = {"kind": kind, "x1": round(rect[0], 3), "y1": round(rect[1], 3),
             "x2": round(rect[2], 3), "y2": round(rect[3], 3), "h": round(h, 2),
             "roof": roof}
        if shape:
            m["shape"] = shape
        massing.append(m)

    for s in (gate, hall, lodg):
        box("range", s.rect(s.u0, s.u1, 0.0, s.depth), range_h, "gable")
    if not kc:
        box("range", svc.rect(svc.u0, svc.u1, 0.0, svc.depth), range_h, "gable")
    else:
        arm = (svc.run - kc_len) / 2.0
        box("range", svc.rect(svc.u0, svc.u1, svc.depth - kc_in, svc.depth),
            range_h, "gable")
        box("range", svc.rect(svc.u0, svc.u1, 0.0, kc_out), 4.6 + 3.4, "gable")
        box("range", svc.rect(svc.u0, svc.u0 + arm, kc_out, kc_out + kc_gap),
            4.6 + 3.4, "gable")
        box("range", svc.rect(svc.u1 - arm, svc.u1, kc_out, kc_out + kc_gap),
            4.6 + 3.4, "gable")
    for c in ("NW", "NE", "SW", "SE"):
        tower, left = corners[c]
        h = range_h + (4.6 if c in ("NW", "SE") else 2.8)
        if style["tower_shape"] == "round" and c in corner_shapes:
            _poly, _rect, t_rect = corner_shapes[c]
            t_shape = "cyl"
        else:
            t_rect = tower
            t_shape = "box"
        box("tower", t_rect, h, "merlons", t_shape)
        if left is not None:
            box("range", left, 4.6 + 3.4, "gable")
    box("gate", (gate.rect(g0, g1, 0.0, 0.0)[0], y_s_out - 3.2,
                 gate.rect(g0, g1, 0.0, 0.0)[2], y_s_out), range_h + 2.4, "merlons")

    return {
        "version": PLAN_VERSION, "fort_id": fort_id, "seed": seed, "tier": tier,
        "arch_tier": arch_tier, "archetype": "courtyard_house", "storeys": storeys,
        "width": round(W, 3), "length": round(L, 3),
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],
        "style": style, "massing": massing, "courts": courts,
        "rooms": d.rooms, "doors": d.doors, "stairs": d.stairs,
        "entrance": {"room": "gate_passage", "x": round(gmid, 3), "y": round(y_s_out, 3)},
        "_mirror": mirror,
        "_waives": sorted(waives),
    }


def _span(d, a, b, min_span=0.9):
    from .geometry import door_point
    return door_point(d.by_key[a]["rect"], d.by_key[b]["rect"], min_span=min_span)


def _link_corners(d, corners, locked=None):
    """Door every z0 corner room to the range rooms it truly abuts. A corner
    block touches the court at one POINT only, so its rooms reach the house
    through the two ranges beside them — never through the court."""
    locked = locked or {}
    z0 = [r for r in d.rooms if r["z"] == 0 and r["kind"] not in ("courtyard", "kitchen_court")]
    corner_rects = [t for t, _ in corners.values()]
    c_rooms = [r for r in z0 if any(all(abs(r["rect"][i] - t[i]) < 0.011 for i in range(4))
                                    for t in corner_rects) or r.get("poly")]
    r_rooms = [r for r in z0 if r not in c_rooms and not any(r["key"].endswith(f"_left{i}") for i in range(10))]
    for cr in c_rooms:
        for rr in r_rooms:
            if G.has_shape(cr) or G.has_shape(rr):
                pt = G.shared_segment_point(cr, rr, min_span=0.9)
            else:
                pt = G.door_point(cr["rect"], rr["rect"], min_span=0.9)
            if pt:
                if locked.get(cr["key"]):
                    d.door(rr["key"], cr["key"], locked=True, dc=15, kind="gate")
                else:
                    d.door(rr["key"], cr["key"])
