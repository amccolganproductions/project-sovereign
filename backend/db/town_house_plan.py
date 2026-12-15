"""THE TOWN HOUSES (P8b, 2026-11-15): the ordinary homes of a town or a village -- the Small House, the Big House and the
Large Farm House of the charter and the v2 town plan -- laid out on the POI interiors engine (db/landmark_plans.py: the
plan builder, the deterministic ids, the emitter; db/landmark_zones.py: the zones furnishing on room_catalog.Fitter),
the way db/town_shop_plan.py lays out the shops, instead of poi_generator's three fixed kits (the Small House's
"Workshop" across the front, "Living Hall" and "Sleeping Chamber" over it; the Big House's parlour, kitchen and great
hall over three storeys; the farm's byre, peasant hall and dairy in three bands).

The user (11-14, on the shops): "they all have the same layout. I would like to see more procedural generation, so the
buildings don't look the same every time you visit the same type in a different city!"; then "Yes, houses will need an
update too". His standing rules: grown and asymmetric is the norm, the regular a rare seeded case; the variety keyed on
the INDIVIDUAL building, large enough for a visitor to notice (an arrangement, not a jitter); rooms fit their furniture.

THE FORMS (a seeded choice among those the house's real lot fits, as the shops' are):

  the Small House (lots 3.8-9.6 x 7-12 m)
    cot          the one-room cottage: the hall with its fire, a LADDER to a sleeping loft over the back (a store or a
                 bower beside the ladder), or over the street end with the ladder by the door
    two_cell     the hall and the chamber: the hall at the street, the chamber and a ladder behind (a loft over them), or a
                 workroom at the street and the hall behind; on a wide lot the chamber beside the hall
    two_up       two-up two-down: the hall at the street, a kitchen or a workroom behind, a straight STAIR at the back, by
                 the door or between the two rooms, a chamber over each room
  the Big House (lots 7-13.6 x 8-22 m)
    jettied      the townhouse with its HALL UPSTAIRS over the street: a parlour below (a counting room beside it on a
                 wide lot), the stair straight behind, the kitchen and the buttery behind that, the chambers over them
    hall_house   the hall house: the street door into a SCREENS PASSAGE between the parlour and the buttery (the stair
                 on one side or the other), the HALL behind it open to the roof, the kitchen and the stores at the back,
                 the chambers only over the front range
    courtyard    the house round a yard: the hall and the parlour across the street front, a WING down one side (the
                 stair, the kitchen, the stores) and an open YARD in the angle
    double_pile  the regular house (rare): a passage from the door to the stair, two rooms either side of it on both floors
  the Large Farm House (lots 10-18 x 15-28 m)
    longhouse    hall and byre under one roof: the hall (an inner room beside it) at the street, a CROSS PASSAGE across the
                 house, the BYRE behind with its stalls, the barn at the back; the loft over the byre by a ladder, or a
                 chamber over the house end by a stair
    laithe       the house and the byre side by side: the house's rooms down one side, the byre and the barn down the
                 other, the byre at the street or behind the barn
    yard_farm    the farmhouse round its yard: the hall range at the street, the byre down one side and the barn or the
                 stable down the other, an open yard between them (a barn across the back closing it on a long lot)

A lot no form of its kind fits takes a smaller kind's (a Big House on a small lot is a two-up house, furnished as a
Big House); a lot under the least or over the most keeps poi_generator's kit.

WITHIN A FORM, keyed on the building (the town and the lot, never the structure's uuid): where the ladder or the stair
stands, which room is at the street, what the back room is, the depth of the hall, the order of the back rooms, the
wall the fire prefers. Then the hand (the mirror), keyed on the lot, or on a corner plot set by its open side. THE STREET
DOOR IS THE TOWN'S (town_plan._brec, the one-frame law): the front face's middle; a form moves the rooms round it.

FIT, NOT OVERFLOW (PLAN_D W3): the plan is furnished once on trial (the very fitter its emission uses) and a room that
cannot take its pieces sheds them -- the clutter first, then a store emptied to its light, a parlour or a workroom
turned to a store -- and a form whose hall cannot take its fire and its board, whose doors or beds a walker cannot
reach, gives way to the next the lot fits (town_shop_plan's trial and its walk).

THE ROW: a side wall a row neighbour stands against is a PARTY wall (no window in it, a fire may stand on its stack); a
loft's side over an open room below is a VOID wall (neither a window nor a fire).

WHO READS WHAT. presence_seed stands the household by day in the room whose role is `hall` -- the house's HALL (the
upstairs hall of a jettied house; never the screens passage or the cross passage the street door opens into) -- and by
night in the bed sleep_assign deals; the beds are laid for the household the house is built for (house_berths: the
household is minted after its rooms, so a larger one is topped up with bedrolls on the first visit,
generate_on_demand.ensure_enough_beds, as every house always was). A stored interior is never re-planned (generate_house
_interior runs only for a structure with no rooms).
"""

import math

from db import landmark_plans as lp
from db import landmark_zones as lz
from db import town_hall_plan as th
from db import town_shop_plan as ts
from db.siting import unit as _unit

HOUSE_KINDS = {"Small House": "small", "Big House": "big", "Large Farm House": "farm",
               # P8c: the older slot names take their kind's forms too (the wilderness Farmstead does not: 10 m square, no lot)
               "Cottage": "small", "Longhouse": "farm", "Farmhouse": "farm"}
HOUSE_PLAN_VERSION = 1           # written on every Room blob (`house_plan`); the form is on the blob as `house_form`

MIN_LOT = {"small": (3.6, 6.5), "big": (4.4, 7.0), "farm": (4.4, 7.0)}     # under this the old kit keeps it
MAX_LOT = {"small": (11.0, 14.0), "big": (16.5, 25.0), "farm": (21.0, 31.0)}  # over it too (no charter lot is so big)
KIND_AREA = {"small": 62.0, "big": 190.0, "farm": 270.0}                   # the kind's usual lot (house_means)
CELL_LEAST = ts.CELL_LEAST       # no room narrower (validate_plan's floor is 1.9)
LADDER = ts.LADDER               # (2.0, 2.6): a loft ladder's room
STAIR_S = (2.0, 3.0)             # a small house's straight stair (its width, its length)
STAIR_LEN = 3.6                  # a big house's stair room (its width ts.stair_w)
PASSAGE_HALF = 1.4               # half a screens passage (the street door stands in its middle, 1.3 m clear a side)
DOOR_CLEAR = 1.35                # a street-door room's side wall keeps at least this off the door
ROOM_MOST = 8.5                  # a living room's most width: a wider lot gives the rest to a room beside it
BACK_MOST = 6.0                  # a back band's most depth (a long lot gets more rows, never a barn)

FORMS = ("cot", "two_cell", "two_up", "jettied", "hall_house", "courtyard", "double_pile", "longhouse", "laithe",
         "yard_farm")
KIND_FORMS = {"small": ("cot", "two_cell", "two_up"),
              "big": ("jettied", "hall_house", "courtyard", "double_pile"),
              "farm": ("longhouse", "laithe", "yard_farm")}


def _u(key, tag):
    return _unit(f"{key}|{tag}")


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _n(rect, per, lo=1, hi=6):
    return max(lo, min(hi, int(_area(rect) / per)))


def _ok(rect):
    return rect[2] - rect[0] >= CELL_LEAST - 1e-6 and rect[3] - rect[1] >= CELL_LEAST - 1e-6


def kind_of(subcategory):
    return HOUSE_KINDS.get(subcategory)


# ---------------------------------------------------------------------------
# THE HOUSE'S MEANS AND ITS HOUSEHOLD
# ---------------------------------------------------------------------------
def default_tier(kind, subcategory=None):
    """The tier a house is furnished by when the caller knows no town's (poi_generator.poor_household: the farm and
    the Cottage are humble houses, lit by rushlights -- fittings_probe F8)."""
    return "poor" if kind == "farm" or subcategory == "Cottage" else "middling"


def house_means(kind, tier, w, l, key):
    """The house's means: the town's tier, a step up for a lot well over the kind's usual (a seeded half of them) and
    a step down for one well under it. Pure, stable per `key` (town_shop_plan.house_means' rule)."""
    tiers = th.WEALTH_TIERS
    i = tiers.index(tier if tier in tiers else "middling")
    ratio = (w * l) / KIND_AREA.get(kind, 100.0)
    u = _u(key, "means")
    if ratio >= 1.3 and u < 0.5:
        i += 1
    elif ratio <= 0.75 and u < 0.5:
        i -= 1
    return tiers[max(0, min(len(tiers) - 1, i))]


def house_berths(kind, tier, key):
    """The household the house is built for (its beds): a cottager's family of three or four, a farmer's of four to
    six with his hands, a burgess's of four to six with a servant. Pure, stable per `key`."""
    u = _u(key, "berths")
    if kind == "small":
        return 3 + (1 if u < (0.35 if tier == "poor" else 0.6) else 0)
    base = 4 + int(u * 3)
    return base + (1 if tier == "rich" else 0)


# ---------------------------------------------------------------------------
# THE FORMS A LOT FITS
# ---------------------------------------------------------------------------
def forms_for(kind, w, l, tier="middling"):
    """The forms a w x l lot fits for a house of `kind` (never empty for a lot of MIN_LOT or more)."""
    fits = []
    if kind == "small":
        if w * l <= 80.0 or tier == "poor" or w < 4.4:
            fits.append("cot")
        if w >= 4.4 and l >= 7.0:
            fits.append("two_cell")
        if w >= 4.4 and l >= 8.4:
            fits.append("two_up")
    elif kind == "big":
        if w >= 6.8 and l >= 10.0:
            fits.append("jettied")
        if w >= 9.0 and l >= 13.0:
            fits.append("hall_house")
        if w >= 10.0 and l >= 14.0:
            fits.append("courtyard")
        if w >= 9.6 and 10.0 <= l <= 18.0:
            fits.append("double_pile")
    else:
        if w >= 9.0 and l >= 14.0:
            fits.append("longhouse")
        if w >= 11.0 and l >= 15.0:
            fits.append("laithe")
        if w >= 12.0 and l >= 18.0:
            fits.append("yard_farm")
    if not fits:
        # a lot too small for its kind's forms: a smaller house's (furnished by its own kind)
        fits = [f for f in ("two_up", "two_cell", "cot") if f in forms_for("small", w, l, "middling")] or ["cot"]
    return fits


def _sub_fits(subcategory, fits, tier):
    """P8c: a slot name narrows its kind's forms: a Cottage is humble (the two-up house only on a wealthy lot), a
    Longhouse is a longhouse or a laithe. Never empties `fits` (a lot too small keeps what it fits)."""
    keep = fits
    if subcategory == "Cottage":
        keep = [f for f in fits if f != "two_up" or tier == "rich"]
    elif subcategory == "Longhouse":
        keep = [f for f in fits if f in ("longhouse", "laithe")]
    return keep or fits


def _form_weight(form, w, l, tier, lot):
    row = bool(lot) and bool(lot.get("touch_left")) and bool(lot.get("touch_right"))
    corner = bool(lot) and (bool(lot.get("touch_left")) != bool(lot.get("touch_right")))
    free = not row and not corner
    poor = tier == "poor"
    if form == "cot":
        return 3.0 if poor else (1.6 if w * l < 50.0 else 0.8)
    if form == "two_cell":
        return 2.0 + (1.0 if poor else 0.0)
    if form == "two_up":
        return (1.2 if poor else 2.4) + (1.2 if row else 0.0)
    if form == "jettied":
        return 2.0 + (2.0 if row else 0.0) + (1.0 if tier == "rich" else 0.0)
    if form == "hall_house":
        return 2.2 + (1.0 if free else 0.0)
    if form == "courtyard":
        return 1.8 + (1.2 if corner or free else 0.0)
    if form == "double_pile":
        return 0.6            # the regular house: a rare seeded case (the user's rule)
    if form == "longhouse":
        return 3.0 + (1.0 if poor else 0.0)
    if form == "laithe":
        return 2.2
    return 2.0 + (1.0 if tier == "rich" else 0.0) + (1.0 if lot and lot.get("yard", 0.0) >= 10.0 else 0.0)


def choose_form(kind, w, l, key, tier="middling", lot=None, fits=None):
    """The seeded form among those the lot fits (weighted: the poor take the cot and the longhouse, a row the two-up
    and the jettied house, a free-standing lot the hall house, a corner the courtyard house more often)."""
    fits = list(fits or forms_for(kind, w, l, tier))
    ws = [_form_weight(f, w, l, tier, lot) for f in fits]
    t = _u(key, "form") * sum(ws)
    for f, wt in zip(fits, ws):
        if t < wt:
            return f
        t -= wt
    return fits[-1]


def form_variety(kind, key, form):
    """The arrangement within the form (pure, stable per `key`): what a visitor sees differ between two houses of one
    form -- where the ladder or the stair stands, which room is at the street, what the back room is, the hall's depth,
    the order of the back rooms, the wall the hall's fire prefers."""
    pick = th._pick
    return {
        "loft_end": pick(("back", "back", "front"), key, "loft_end"),          # cot: the loft over the back or the street
        "loft_deep": _u(key, "loft_deep") < 0.5,                              # cot: a deep loft or a shallow one
        "nook": pick(("bower", "store", "bower"), key, "nook"),               # cot: the room beside the ladder
        "cot_row": pick(("nook", "bower_mid", "ladder_mid"), key, "cot_row"),  # cot: the order of its bands
        "front_room": pick(("hall", "hall", "workroom"), key, "front_room"),  # two_cell: the room at the street
        "chamber_at": pick(("behind", "beside"), key, "chamber_at"),          # two_cell
        "stair": pick(("back", "front", "middle"), key, "stair"),             # two_up: where the stair stands
        "back": pick(("kitchen", "workroom", "kitchen"), key, "back"),        # two_up: the back room
        "craft": pick(("loom", "spinning", "bench"), key, "craft"),           # a workroom's work
        "hall_f": pick((0.38, 0.45, 0.52), key, "hall_f"),                    # the hall's depth (a share of the lot)
        "front_split": _u(key, "front_split") < 0.6,                          # jettied: a counting room beside
        "stair_end": pick(("service", "solar"), key, "stair_end"),            # hall_house: the stair's end
        "loft": pick(("byre", "house"), key, "loft"),                         # longhouse: the loft over which end
        "inner": pick(("chamber", "dairy", "chamber"), key, "inner"),         # longhouse: the inner room
        "byre_at": pick(("front", "back"), key, "byre_at"),                   # laithe: the byre at the street or behind
        "back_range": _u(key, "back_range") < 0.5,                            # yard_farm: a barn closing the yard
        "hearth": pick(("side", "back", "side"), key, "hearth"),              # the hall's fire: a side wall or the back
        "fill": th._shuffled(("store", "buttery", "pantry", "brewhouse"), key, "fill"),
        "farm_fill": th._shuffled(("barn", "stable", "store", "dairy"), key, "farm_fill"),
    }


# ---------------------------------------------------------------------------
# THE GEOMETRY. Every form is written UNMIRRORED: the street at y = -l/2, the door at (0, -l/2), its feature side (the
# ladder's, the stair's, the wing's) the EAST. g = {"cells": [(key, what, rect)] tiling the lot, "stair": the stair's
# rect (both storeys), "ups": [(where, rect)] the upper storey's rooms round it, "entry": the street door's room, "day":
# the household's room by day, "stair_kind"}. None when the lot leaves a sliver the form cannot be.
# ---------------------------------------------------------------------------
def _cut(lo, hi, most, least=2.4):
    return th._split(lo, hi, most, least)


def _rows(x1, x2, ya, yz, most=BACK_MOST, least=2.4):
    ys = _cut(ya, yz, most, least)
    return [(x1, ys[i], x2, ys[i + 1]) for i in range(len(ys) - 1)]


def _cols(xa, xz, y1, y2, most=ROOM_MOST, least=3.0):
    xs = _cut(xa, xz, most, least)
    return [(xs[i], y1, xs[i + 1], y2) for i in range(len(xs) - 1)]


def _strip(rect, most=4.8, least=2.4):
    """A strip of upper floor cut along its LONG axis into rooms no longer than `most`."""
    x1, y1, x2, y2 = rect
    if (y2 - y1) >= (x2 - x1):
        return _rows(x1, x2, y1, y2, most, least)
    return _cols(x1, x2, y1, y2, most, least)


def _ring_up(region, stair, yf=None):
    """The upper storey over `region` round the stair (whose rect lies inside it): [(where, rect)] -- "front" (a band
    across the region's street end: the upstairs hall), "landing" (the band before the stair, across the region), "side"
    (the strips beside the stair, cut along their length) and "back" (the band behind it, across the region, cut into
    rooms no wider than 5.2 m) -- so no room is a long slot behind the stair. None when a sliver would be left."""
    rx1, ry1, rx2, ry2 = region
    sx1, sy1, sx2, sy2 = stair
    if not (rx1 - 1e-6 <= sx1 and sx2 <= rx2 + 1e-6 and ry1 - 1e-6 <= sy1 and sy2 <= ry2 + 1e-6):
        return None
    cells = []
    y_lo = ry1
    if yf is not None:
        yf = min(yf, sy1)
        if sy1 - yf < CELL_LEAST:
            yf = sy1
        if yf - ry1 < CELL_LEAST:
            return None
        cells.append(("front", (rx1, ry1, rx2, yf)))
        y_lo = yf
    h = sy1 - y_lo
    side_lo = sy1
    if h >= 3.0 - 1e-6:
        cells += [("landing", r) for r in _cols(rx1, rx2, y_lo, sy1, 6.0, 2.6)]
    elif h >= CELL_LEAST - 1e-6:
        # a shallow band before the stair is no row of rooms (a string of 2 m slots): the landing is the stair's own
        # column, and the rooms beside the stair run forward to the band's front
        cells.append(("landing", (sx1, y_lo, sx2, sy1)))
        side_lo = y_lo
    elif h > 1e-6:
        return None
    for a, b in ((rx1, sx1), (sx2, rx2)):
        if b - a >= CELL_LEAST - 1e-6:
            cells += [("side", r) for r in _strip((a, side_lo, b, sy2))]
        elif b - a > 1e-6:
            return None
    h = ry2 - sy2
    if h >= CELL_LEAST - 1e-6:
        for row in _rows(rx1, rx2, sy2, ry2, 5.2, 2.4):
            cells += [("back", r) for r in _cols(row[0], row[2], row[1], row[3], 6.0, 2.6)]
    elif h > 1e-6:
        return None
    return cells


def _g_cot(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    lw, ll = LADDER
    if v["loft_end"] == "front" and w - lw >= 2.0 * DOOR_CLEAR + 1.9 and l - ll >= 2.4 - 1e-6:
        # THE LOFT OVER THE STREET END: the ladder in the front corner by the door, the nook behind it, the hall the
        # length of the house beside them
        xs = x1 - lw
        stair = (xs, y0, x1, y0 + ll)
        cells = [("hall", "hall", (x0, y0, xs, y1)), ("nook", v["nook"], (xs, y0 + ll, x1, y1))]
        deep = max(ll + 2.0, 0.55 * l) if v["loft_deep"] else ll + 2.0
        top = min(y1, y0 + deep)
        if 0.0 < y1 - top < 1e-6:
            top = y1
        ups = _ring_up((x0, y0, x1, top), stair)
        return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "ladder"}
    row = v["cot_row"]
    if row == "bower_mid" and w < 4.4:
        row = "ladder_mid"          # (a bower between two doors in a 4 m house has no wall left for its bed)
    mid = _clamp(0.3 * l, 2.4, 3.4)
    if row != "nook" and l - ll - mid >= 3.4 - 1e-6:
        # THREE BANDS FROM THE STREET: the hall, then the bower and the ladder behind it, or the ladder and a store
        # behind it (the loft over the two back bands); on a lot wide enough the ladder's band has a store beside it
        yh = y0 + (l - ll - mid)
        cells = [("hall", "hall", (x0, y0, x1, yh))]

        def ladder_band(ya, yb):
            if w - lw >= 2.4 - 1e-6:
                return (x1 - lw, ya, x1, yb), [("nook", "store", (x0, ya, x1 - lw, yb))]
            return (x0, ya, x1, yb), []
        if row == "bower_mid":
            cells.append(("bower", "bower", (x0, yh, x1, yh + mid)))
            stair, extra = ladder_band(yh + mid, y1)
        else:
            stair, extra = ladder_band(yh, yh + ll)
            cells.append(("back", "bower" if v["nook"] == "bower" else "store", (x0, yh + ll, x1, y1)))
        cells += extra
        ups = _ring_up((x0, yh, x1, y1), stair)
        return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall",
                "stair_kind": "ladder_" + row}
    # THE LOFT OVER THE BACK: the ladder in a back corner (a nook beside it where the lot is wide enough)
    hall = (x0, y0, x1, y1 - ll)
    if hall[3] - hall[1] < 3.0 - 1e-6:
        return None
    if w - lw >= 2.4 - 1e-6:
        stair = (x1 - lw, y1 - ll, x1, y1)
        # (a nook under 2.4 m across holds no bed: a store)
        cells = [("hall", "hall", hall), ("nook", v["nook"] if w - lw >= 2.4 - 1e-6 else "store",
                                          (x0, y1 - ll, x1 - lw, y1))]
        d = max(2.0, 0.5 * l - ll) if v["loft_deep"] else 0.0
    else:
        # the narrowest cottage: the ladder across its back, the loft floored over the whole of it (its beds there:
        # a 3.8 m hall has no wall to spare for one)
        stair = (x0, y1 - ll, x1, y1)
        cells = [("hall", "hall", hall)]
        d = l
    y_lo = y1 - ll - d
    if y_lo - y0 < 2.4 - 1e-6:
        # (a short cottage: a shallow loft over its nook, or, with the ladder across the house, a loft the length of it)
        y_lo = y1 - ll if stair[0] > x0 + 1e-6 else y0
    ups = _ring_up((x0, y_lo, x1, y1), stair)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "ladder"}


def _g_two_cell(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    lw, ll = LADDER
    front = v["front_room"]
    if v["chamber_at"] == "beside" and front == "hall":
        # THE CHAMBER BESIDE THE HALL, at the street (its window on it); the ladder behind the chamber, a store beside
        cw = min(_clamp(0.4 * w, 3.0, 4.5), w / 2.0 - DOOR_CLEAR)
        if cw >= 2.6 - 1e-6 and l - ll >= 3.4 - 1e-6:
            xs = x1 - cw
            ys = y1 - ll
            cells = [("hall", "hall", (x0, y0, xs, y1)), ("chamber", "bower", (xs, y0, x1, ys))]
            if cw - lw >= 2.0 - 1e-6:
                stair = (x1 - lw, ys, x1, y1)
                cells.append(("store", "store", (xs, ys, x1 - lw, y1)))
            else:
                stair = (xs, ys, x1, y1)
            # the loft over the chamber's end of the house, the hall open to its roof
            ups = _ring_up((xs, y0, x1, y1), stair)
            return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "ladder"}
    # THE BACK BAND: the chamber (or, behind a workroom, the hall) and the ladder behind the street room
    band = _clamp(0.45 * l, 3.0, 5.2) if front == "hall" else _clamp(0.55 * l, 3.4, 6.0)
    if l - band < 3.0 - 1e-6:
        band = l - 3.0
    if band < ll or w - lw < 2.4 - 1e-6:
        return None
    yb = y1 - band
    back_what = "bower" if front == "hall" else "hall"
    cells = [("front", front, (x0, y0, x1, yb)), ("back", back_what, (x0, yb, x1 - lw, y1))]
    if band - ll >= 2.0 - 1e-6:
        stair = (x1 - lw, y1 - ll, x1, y1)
        cells.append(("buttery", "buttery", (x1 - lw, yb, x1, y1 - ll)))
    else:
        stair = (x1 - lw, yb, x1, y1)
    ups = _ring_up((x0, yb, x1, y1), stair)
    day = "front" if front == "hall" else "back"
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "front", "day": day, "stair_kind": "ladder"}


def _back_pair(back, rect):
    """A two-up house's back band: the back room, and on a wide lot a pantry beside it (never a 9 m kitchen)."""
    x1, y1, x2, y2 = rect
    if x2 - x1 >= 7.4 - 1e-6:
        xm = x1 + _clamp(0.62 * (x2 - x1), 4.2, (x2 - x1) - 2.4)
        return [("back", back, (x1, y1, xm, y2)), ("pantry2", "pantry" if back == "kitchen" else "store", (xm, y1, x2, y2))]
    return [("back", back, rect)]


def _g_two_up(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    sw, sl = STAIR_S
    st = v["stair"]
    if st == "front" and (w - sw) / 2.0 < DOOR_CLEAR + 0.05 + (sw - w / 2.0 if sw > w / 2.0 else 0.0):
        st = "back"
    if st == "front" and x1 - sw < DOOR_CLEAR:
        st = "back"
    if st == "middle" and l < 3.4 + sl + 2.6:
        st = "back"
    back = v["back"]
    if st == "middle":
        ym = y0 + _clamp(0.42 * l, 3.4, l - sl - 2.6)
        stair = (x1 - sw, ym, x1, ym + sl)
        cells = [("hall", "hall", (x0, y0, x1, ym)), ("lobby", "lobby", (x0, ym, x1 - sw, ym + sl))]
        cells += _back_pair(back, (x0, ym + sl, x1, y1))
        ups = _ring_up((x0, y0, x1, y1), stair, yf=ym)
    elif st == "front":
        yb = y0 + _clamp(v["hall_f"] * l, max(3.4, sl), l - 2.6)
        if yb - y0 - sl >= 2.0 - 1e-6:
            stair = (x1 - sw, y0, x1, y0 + sl)
            cells = [("hall", "hall", (x0, y0, x1 - sw, yb)), ("pantry", "pantry", (x1 - sw, y0 + sl, x1, yb))]
        else:
            stair = (x1 - sw, y0, x1, yb)
            cells = [("hall", "hall", (x0, y0, x1 - sw, yb))]
        cells += _back_pair(back, (x0, yb, x1, y1))
        ups = _ring_up((x0, y0, x1, y1), stair)
    else:
        yb = y0 + _clamp(v["hall_f"] * l, 3.4, l - sl)
        bd = y1 - yb
        if bd - sl >= 2.0 - 1e-6:
            stair = (x1 - sw, y1 - sl, x1, y1)
            cells = [("hall", "hall", (x0, y0, x1, yb)), ("back", back, (x0, yb, x1 - sw, y1)),
                     ("pantry", "pantry", (x1 - sw, yb, x1, y1 - sl))]
        else:
            stair = (x1 - sw, yb, x1, y1)
            cells = [("hall", "hall", (x0, y0, x1, yb)), ("back", back, (x0, yb, x1 - sw, y1))]
        ups = _ring_up((x0, y0, x1, y1), stair, yf=yb)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "stair_" + st}


def _g_jettied(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(0.32 * l, 3.6, 5.6)
    yb = y0 + df
    cells = []
    if v["front_split"] and w >= 9.6 - 1e-6:
        xs = max(DOOR_CLEAR, min(x1 - 3.2, x0 + 0.6 * w))
        cells += [("parlour", "parlour", (x0, y0, xs, yb)), ("office", "office", (xs, y0, x1, yb))]
    else:
        cells.append(("parlour", "parlour", (x0, y0, x1, yb)))
    sw = ts.stair_w(w)
    if w - sw < 4.0 - 1e-6:
        sw = max(2.0, w - 4.0)
    stair = (x1 - sw, yb, x1, yb + STAIR_LEN)
    if y1 - stair[3] < CELL_LEAST and y1 - stair[3] > 1e-6:
        stair = (x1 - sw, yb, x1, y1)
    for j, rect in enumerate(_rows(x1 - sw, x1, stair[3], y1) if y1 - stair[3] > 1e-6 else []):
        cells.append((f"store_e{j}", "store", rect))
    xm = x1 - sw
    rest = y1 - yb
    yk = yb + _clamp(0.45 * rest, 3.4, 5.5)
    if y1 - yk < 2.4 - 1e-6:
        yk = y1
    cells.append(("kitchen", "kitchen", (x0, yb, xm, yk)))
    fill = list(v["fill"])
    for j, rect in enumerate(_rows(x0, xm, yk, y1) if y1 - yk > 1e-6 else []):
        cells.append((f"back{j}", fill[j % len(fill)], rect))
    ups = _ring_up((x0, y0, x1, y1), stair, yf=yb)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "parlour", "day": "hall_up", "stair_kind": "behind"}


def _g_hall_house(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(0.3 * l, 4.8, 6.0)
    if df < STAIR_LEN + 2.0 and l - (STAIR_LEN + 2.0) >= 7.6 - 1e-6:
        df = STAIR_LEN + 2.0          # (a front range deep enough for the stair and a room before it)
    yb = y0 + df
    xa, xb = -PASSAGE_HALF, PASSAGE_HALF
    if xa - x0 < 3.0 - 1e-6:
        return None
    sw = 2.2
    cells = [("passage", "screens", (xa, y0, xb, yb))]
    # the stair's end (the service end, E, beside the buttery; or the solar end, W, behind the parlour)
    if v["stair_end"] == "service":
        side = (xb, x1)
        cells.append(("parlour", "parlour", (x0, y0, xa, yb)))
    else:
        side = (x0, xa)
        cells.append(("buttery", "buttery", (xb, y0, x1, yb)))
    a, b = side
    sx1, sx2 = (b - sw, b) if v["stair_end"] == "service" else (a, a + sw)
    if df - STAIR_LEN >= 2.0 - 1e-6:
        stair = (sx1, yb - STAIR_LEN, sx2, yb)
        cells.append(("frontroom", "buttery" if v["stair_end"] == "service" else "parlour", (a, y0, b, yb - STAIR_LEN)))
        if (b - a) - sw >= 2.0 - 1e-6:
            rest = (a, yb - STAIR_LEN, b - sw, yb) if v["stair_end"] == "service" else (a + sw, yb - STAIR_LEN, b, yb)
            cells.append(("pantry", "pantry" if v["stair_end"] == "service" else "closet", rest))
        else:
            stair = (a, yb - STAIR_LEN, b, yb)
    else:
        stair = (sx1, y0, sx2, yb)
        if (b - a) - sw >= 2.0 - 1e-6:
            rest = (a, y0, b - sw, yb) if v["stair_end"] == "service" else (a + sw, y0, b, yb)
            cells.append(("frontroom", "buttery" if v["stair_end"] == "service" else "parlour", rest))
        else:
            stair = (a, y0, b, yb)
    yh = yb + _clamp(v["hall_f"] * (l - df), 5.0, 8.5)
    if y1 - yh < 2.6 - 1e-6:
        yh = y1
    cells.append(("hall", "hall", (x0, yb, x1, yh)))
    fill = ["kitchen"] + list(v["fill"])
    j = 0
    if y1 - yh > 1e-6:
        for rrow in _rows(x0, x1, yh, y1):
            for rect in _cols(rrow[0], rrow[2], rrow[1], rrow[3], ROOM_MOST * 0.75, 3.0):
                cells.append((f"back{j}", fill[j % len(fill)], rect))
                j += 1
    # the chambers only over the front range: the hall is open to its roof
    ups = _ring_up((x0, y0, x1, yb), stair)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "passage", "day": "hall",
            "stair_kind": v["stair_end"]}


def _g_courtyard(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    fr = _clamp(0.34 * l, 4.6, 6.2)
    yf = y0 + fr
    xs = max(DOOR_CLEAR, min(x1 - 3.4, x0 + 0.56 * w))
    cells = [("hall", "hall", (x0, y0, xs, yf)), ("parlour", "parlour", (xs, y0, x1, yf))]
    ww = _clamp(0.36 * w, 3.6, 5.2)
    xw = x1 - ww
    if xw - x0 < 3.4 - 1e-6:
        return None
    sw = 2.4
    if ww - sw >= 2.0 - 1e-6:
        stair = (x1 - sw, yf, x1, yf + STAIR_LEN)
        cells.append(("lobby", "lobby", (xw, yf, x1 - sw, yf + STAIR_LEN)))
    else:
        stair = (xw, yf, x1, yf + STAIR_LEN)
    rest = y1 - stair[3]
    if rest < 2.6 - 1e-6:
        return None
    wing = _rows(xw, x1, stair[3], y1, 5.0)
    fill = ["kitchen"] + list(v["fill"])
    for j, rect in enumerate(wing):
        cells.append((f"wing{j}", fill[j % len(fill)], rect))
    cells.append(("yard", "yard", (x0, yf, xw, y1)))
    # the chambers over the front range and the stair's lobby (the wing's lean-to and the yard open)
    ups = [("side", r) for r in _cols(x0, x1, y0, yf, 5.2, 3.0)]
    if stair[0] > xw + 1e-6:
        ups.append(("landing", (xw, yf, stair[0], stair[3])))
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "wing"}


def _g_double_pile(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    xa, xb = -PASSAGE_HALF, PASSAGE_HALF
    if xa - x0 < 3.4 - 1e-6:
        return None
    ys = y1 - STAIR_LEN
    if ys - y0 < 4.0 - 1e-6:
        return None
    stair = (xa, ys, xb, y1)
    ym = y0 + _clamp(0.5 * l, 3.6, l - 3.4)
    cells = [("passage", "lobby", (xa, y0, xb, ys)),
             ("parlour", "parlour", (x0, y0, xa, ym)), ("kitchen", "kitchen", (x0, ym, xa, y1)),
             ("hall", "hall", (xb, y0, x1, ym)), ("buttery", "buttery", (xb, ym, x1, y1))]
    ups = [("landing", (xa, y0, xb, ys)), ("side", (x0, y0, xa, ym)), ("side", (x0, ym, xa, y1)),
           ("side", (xb, y0, x1, ym)), ("side", (xb, ym, x1, y1))]
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "passage", "day": "hall", "stair_kind": "centre"}


def _house_band(x0, x1, y0, yh, extra_what="dairy", inner_what="chamber", inner_w=None):
    """The farm's house end, from the street: the hall (the street door in it) and the inner room beside it on the E;
    a lot wider than a hall and its inner room gives the rest to a room on the W."""
    w = x1 - x0
    iw = inner_w if inner_w is not None else _clamp(0.32 * w, 3.2, 4.6)
    xi = x1 - iw
    if xi < DOOR_CLEAR:
        xi = DOOR_CLEAR
        iw = x1 - xi
    if iw < 2.6 - 1e-6:
        return None, None
    xa = x0
    cells = []
    if xi - x0 > ROOM_MOST + 1.5:
        xa = max(xi - ROOM_MOST, x0 + 3.0)
        if xa > -DOOR_CLEAR:
            xa = -DOOR_CLEAR
        if xa - x0 >= 3.0 - 1e-6:
            cells.append(("extra", extra_what, (x0, y0, xa, yh)))
        else:
            xa = x0
    cells.append(("hall", "hall", (xa, y0, xi, yh)))
    return cells, (xi, x1)


def _g_longhouse(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    hd = _clamp(v["hall_f"] * l * 0.8, 5.0, 8.0)
    yh = y0 + hd
    loft = v["loft"]
    inner_what = v["inner"]
    if loft == "house" and hd < STAIR_LEN + 2.6:
        loft = "byre"
    cells, inner = _house_band(x0, x1, y0, yh, extra_what="dairy" if inner_what == "chamber" else "bower",
                               inner_what=inner_what)
    if cells is None:
        return None
    xi, _xe = inner
    sw = 2.4
    yp = yh + 2.4                              # the cross passage across the house
    cells.append(("passage", "cross", (x0, yh, x1, yp)))
    if loft == "house":
        stair = (x1 - sw, yh - STAIR_LEN, x1, yh)
        cells.append(("inner", inner_what, (xi, y0, x1, yh - STAIR_LEN)))
        if (x1 - xi) - sw >= 2.0 - 1e-6:
            cells.append(("innerstore", "store", (xi, yh - STAIR_LEN, x1 - sw, yh)))
        else:
            stair = (xi, yh - STAIR_LEN, x1, yh)
        ups = _ring_up((x0, y0, x1, yh), stair)
    else:
        cells.append(("inner", inner_what, (xi, y0, x1, yh)))
        stair = None
        ups = None
    # the byre (a stable or a second byre beside it on a wide lot), then the barn at the back
    back = y1 - yp
    lw, ll = LADDER
    bd = _clamp(0.62 * back, 4.5, 9.0)
    if back - bd < 2.6 - 1e-6:
        bd = back - 2.6 if back - 2.6 >= 4.0 else back
    yz = yp + bd
    bx2 = x1
    if loft == "byre" and y1 - yz <= 1e-6:
        # no barn behind the byre: the ladder stands in the byre's corner
        stair = (x1 - lw, yp, x1, y1)
        bx2 = x1 - lw
    byres = _cols(x0, bx2, yp, yz, 9.5, 4.0)
    fill = list(v["farm_fill"])
    for j, rect in enumerate(byres):
        cells.append((f"byre{j}", "byre" if j == 0 else ("stable" if "stable" in fill[:2] else "byre"), rect))
    if y1 - yz > 1e-6:
        bh = y1 - yz
        if loft == "byre":
            if bh >= ll + 2.0:
                stair = (x1 - lw, y1 - ll, x1, y1)
                cells.append(("feed", "store", (x1 - lw, yz, x1, y1 - ll)))
            else:
                stair = (x1 - lw, yz, x1, y1)
            for j, rect in enumerate(_cols(x0, x1 - lw, yz, y1, 8.0, 3.0)):
                cells.append((f"barn{j}", "barn" if j == 0 else fill[j % len(fill)], rect))
        else:
            for j, rect in enumerate(_cols(x0, x1, yz, y1, 8.0, 3.0)):
                cells.append((f"barn{j}", "barn" if j == 0 else fill[j % len(fill)], rect))
    if loft == "byre":
        if stair is None:
            return None
        ups = _ring_up((x0, yp, x1, y1), stair)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "loft_" + loft}


def _g_laithe(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    bw = _clamp(0.4 * w, 4.4, 6.5)
    xs = x1 - bw
    if xs < DOOR_CLEAR:
        xs = DOOR_CLEAR
        bw = x1 - xs
    if bw < 4.0 or xs - x0 < 5.0 - 1e-6:
        return None
    hd = _clamp(v["hall_f"] * l * 0.85, 4.6, 7.0)
    yh = y0 + hd
    cells = [("hall", "hall", (x0, y0, xs, yh))]
    sw = 2.4
    # behind the hall the stair (against the byre's wall) and the kitchen beside it, then the house's back rooms
    stair = (xs - sw, yh, xs, yh + STAIR_LEN)
    if y1 - stair[3] < 2.6 - 1e-6:
        return None
    cells.append(("kitchen", "kitchen", (x0, yh, xs - sw, stair[3])))
    for j, rect in enumerate(_rows(x0, xs, stair[3], y1, 5.0)):
        cells.append((f"house{j}", ("dairy", "buttery", "store")[j % 3], rect))
    bd = _clamp(0.55 * l, 6.0, 12.0)
    if l - bd < 3.0 - 1e-6:
        bd = l - 3.0
    if v["byre_at"] == "front":
        cells += [("byre", "byre", (xs, y0, x1, y0 + bd))]
        for j, rect in enumerate(_rows(xs, x1, y0 + bd, y1, 8.0)):
            cells.append((f"barn{j}", "barn" if j == 0 else "stable", rect))
    else:
        for j, rect in enumerate(_rows(xs, x1, y0, y1 - bd, 8.0)):
            cells.append((f"barn{j}", "barn" if j == 0 else "stable", rect))
        cells.append(("byre", "byre", (xs, y1 - bd, x1, y1)))
    # the chambers over the house's side only (the byre and the barn open to their roofs)
    # the chambers over the hall and the kitchen only (the back rooms, the byre and the barn under their own roofs)
    ups = _ring_up((x0, y0, xs, stair[3]), stair, yf=yh)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall", "stair_kind": "byre_" + v["byre_at"]}


def _g_yard_farm(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    fr = _clamp(0.3 * l, 5.8, 7.2)
    yf = y0 + fr
    xs = max(DOOR_CLEAR, min(x1 - 4.4, x0 + 0.58 * w))
    cells = [("hall", "hall", (x0, y0, xs, yf))]
    sw = 2.4
    stair = (x1 - sw, yf - STAIR_LEN, x1, yf)
    cells.append(("chamber", "bower", (xs, y0, x1, yf - STAIR_LEN)))
    if (x1 - xs) - sw >= 2.0 - 1e-6:
        cells.append(("frontstore", "store", (xs, yf - STAIR_LEN, x1 - sw, yf)))
    else:
        stair = (xs, yf - STAIR_LEN, x1, yf)
    ww = min(_clamp(0.28 * w, 3.6, 5.0), (w - 3.4) / 2.0)
    if ww < 3.0 - 1e-6:
        return None
    yz = y1
    if v["back_range"] and (y1 - yf) - 4.4 >= 3.4 - 1e-6:
        yz = y1 - 4.4
    fill = list(v["farm_fill"])
    for j, rect in enumerate(_rows(x0, x0 + ww, yf, y1, 7.0)):
        cells.append((f"west{j}", "byre" if j == 0 else "store", rect))
    for j, rect in enumerate(_rows(x1 - ww, x1, yf, y1, 7.0)):
        cells.append((f"east{j}", ("stable" if "stable" in fill[:2] else "barn") if j == 0 else fill[j % len(fill)],
                      rect))
    if yz < y1:
        cells.append(("backrange", "barn", (x0 + ww, yz, x1 - ww, y1)))
    cells.append(("yard", "yard", (x0 + ww, yf, x1 - ww, yz)))
    ups = _ring_up((x0, y0, x1, yf), stair)
    return {"cells": cells, "stair": stair, "ups": ups, "entry": "hall", "day": "hall",
            "stair_kind": "closed" if yz < y1 else "open"}


_GEOMETRY = {"cot": _g_cot, "two_cell": _g_two_cell, "two_up": _g_two_up, "jettied": _g_jettied,
             "hall_house": _g_hall_house, "courtyard": _g_courtyard, "double_pile": _g_double_pile,
             "longhouse": _g_longhouse, "laithe": _g_laithe, "yard_farm": _g_yard_farm}


# ---------------------------------------------------------------------------
# THE ROOMS: what each part is (style kind, room_role, private: never a passage), its name, its floor
# ---------------------------------------------------------------------------
_ROOM = {
    "hall": ("hall", None, False), "hall_up": ("hall", None, False), "parlour": ("hall", None, False),
    "kitchen": ("kitchen", "kitchen", False), "buttery": ("storage", None, False), "pantry": ("storage", None, False),
    "store": ("storage", None, False), "brewhouse": ("kitchen", None, False), "closet": ("storage", None, False),
    "office": ("workshop", None, False), "workroom": ("workshop", None, False),
    "screens": ("passage", None, False), "cross": ("passage", None, False), "lobby": ("passage", None, False),
    "landing": ("passage", None, False), "stairs": ("stair", None, False),
    "bower": ("bedroom", None, True), "chamber": ("bedroom", None, True), "great": ("bedroom", None, True),
    "garret": ("bedroom", None, True), "loftbed": ("bedroom", None, True),
    "storeloft": ("storage", None, False), "hayloft": ("storage", None, False),
    "byre": ("workshop", None, False), "stable": ("workshop", None, False), "barn": ("storage", None, False),
    "dairy": ("kitchen", None, False), "yard": ("courtyard", None, False),
}
_NAME = {"hall": "Hall", "hall_up": "Hall", "parlour": "Parlour", "kitchen": "Kitchen", "buttery": "Buttery",
         "pantry": "Pantry", "store": "Store Room", "brewhouse": "Brewhouse", "closet": "Closet",
         "office": "Counting Room", "workroom": "Workroom", "screens": "Screens Passage", "cross": "Cross Passage",
         "lobby": "Lobby", "landing": "Landing", "stairs": "Stairs", "bower": "Bower", "chamber": "Chamber",
         "great": "Great Chamber", "garret": "Back Chamber", "loftbed": "Sleeping Loft", "storeloft": "Store Loft",
         "hayloft": "Hay Loft", "byre": "Byre", "stable": "Stable", "barn": "Barn", "dairy": "Dairy", "yard": "Yard"}
_FLOOR = {"kitchen": "stone", "buttery": "stone", "pantry": "stone", "store": "dirt", "brewhouse": "stone",
          "closet": "planks", "screens": "stone", "cross": "stone", "lobby": "planks", "stairs": "stone",
          "byre": "dirt", "stable": "dirt", "barn": "dirt", "dairy": "stone", "yard": "dirt", "workroom": "planks",
          "office": "planks", "parlour": "planks"}
_BEDROOMS = ("bower", "chamber", "great", "garret", "loftbed")


def _hall_floor(tier):
    return {"poor": "dirt", "middling": "rushes", "rich": "planks"}[tier]


# ---------------------------------------------------------------------------
# THE PROGRAMS (landmark_zones ops), written for the UNMIRRORED plan; a mirrored plan's are turned by lz.mirror_op
# ---------------------------------------------------------------------------
def _light(tier, side="S", t=0.5, stand=False, farm=False):
    """A room's light: a poor house's rushlight; else a lantern hung on the wall, or (a living room that stands one,
    never a farm's unless it is rich) a candle stand."""
    if tier == "poor":
        return lz.light("Rushlight Holder", side, t)
    if stand and (not farm or tier == "rich"):
        return lz.light("Candle Stand", side, t)
    return lz.light("Lantern", side, t)


def _hall_ops(rect, var, ctx, cooks, outer):
    tier = var["wealth"]
    big = _area(rect) >= 30.0
    # the hall's fire: on the wall the house prefers (a side wall or the back), else any outer one
    lsides = ctx.get("lsides") or outer
    order = ("W", "E", "N") if var["hearth"] == "side" else ("N", "W", "E")
    sides = tuple(s for s in order if s in outer) + tuple(s for s in order if s in lsides and s not in outer)
    sides += tuple(s for s in ("W", "E", "N", "S") if s not in sides)
    if min(rect[2] - rect[0], rect[3] - rect[1]) < 4.6:
        # A NARROW HALL (a cottage's, a row house's): the fire and its pot, the board against a wall with its stools
        # -- a table and its benches in the middle of a 4 m room leave no way from the street door to the back
        narrow = min(rect[2] - rect[0], rect[3] - rect[1]) < 4.2
        ops = [lz.hearth(sides, 0.5, vignette="hearth_pot" if (cooks and not narrow) else "hearth_bare"),
               lz.wall("Table", "N" if var["hearth"] == "side" else "E", 0.5, must=True),
               lz.scatter(("Stool", "Stool", "Bench"), 2, ("N", "E", "W"))]
    else:
        vign = "hearth_pot" if cooks else ("hearth_corner" if tier != "poor" else "hearth_pot")
        ops = [lz.hearth(sides, 0.5, vignette=vign),
               lz.table(("S", "N", "E", "W"), "table_window" if (tier != "poor" and big) else "table_window_stools")]
    if ctx["kind"] == "big" and tier != "poor":
        ops.append(lz.hang("Tapestry", "N", 0.5))
    if ctx["kind"] == "farm":
        ops.append(lz.rafter("Hung Ham", 0.3, 0.7))
    pool = ("Cupboard", "Chest", "Shelf", "Basket", "Barrel", "Water Bucket", "Bench", "Spinning Wheel")
    if ctx["kind"] == "farm":
        pool = ("Chest", "Barrel", "Basket", "Water Bucket", "Shelf", "Butter Churn", "Sack")
    ops += [lz.scatter(pool, _n(rect, 9.0, 2, 4), ("N", "E", "W")),
            _light(tier, "S", 0.25, stand=True, farm=ctx["kind"] == "farm")]
    if ctx.get("hall_beds"):
        ops.insert(2, lz.sleep("Bed", ctx["hall_beds"], chest="foot"))
    return ops


def _parlour_ops(rect, var, ctx):
    tier = var["wealth"]
    ops = [lz.hearth(("W", "E", "N", "S"), 0.5, vignette="hearth_seat"),
           lz.table(("S", "N", "W", "E"), "desk" if tier == "rich" else "table_window_stools")]
    if tier == "rich":
        ops.append(lz.hang("Tapestry", "N", 0.5))
    ops += [lz.scatter(("Cupboard", "Chest", "Shelf", "Chair"), _n(rect, 10.0, 1, 3), ("N", "E", "W")),
            _light(tier, "N", 0.2, stand=True)]
    return ops


def _bed_ops(rect, var, beds, chest=True, loft=False):
    tier = var["wealth"]
    name = "Straw Pallet" if (loft and tier == "poor") else "Bed"
    # (no chest at a bed's foot: hemmed by a wall, a second bed and the chest, a bed is one nobody can come up to;
    # the chest stands on a wall of its own, the scatter's)
    ops = [lz.sleep(name, beds, chest=None)]
    if not loft and tier != "poor":
        ops.append(lz.wall("Washbasin", "S", 0.8))
    if loft:
        ops = [lz.windows_max(1)] + ops
    ops += [lz.scatter(("Chest", "Stool", "Shelf", "Basket"), _n(rect, 9.0, 1, 2)), ts._small_light(rect, tier)]
    return ops


def _kitchen_ops(rect, var, outer):
    ops = th._kitchen_ops(rect)
    ops[0] = lz.hearth(tuple(outer) + tuple(s for s in ("E", "N", "W", "S") if s not in outer), 0.5,
                       vignette="hearth_pot")
    ops[4] = ts._small_light(rect, var["wealth"])
    return ops


def _store_ops(rect, var, buttery=False):
    ops = th._store_ops(rect, buttery=buttery)
    ops[-1] = ts._small_light(rect, var["wealth"])
    return [lz.windows_max(1)] + ops


def _workroom_ops(rect, var, outer):
    craft = var["craft"]
    walls = tuple(outer) + tuple(s for s in ("N", "E", "W", "S") if s not in outer)
    if craft == "loom" and min(rect[2] - rect[0], rect[3] - rect[1]) >= 2.8:
        ops = [lz.windows_max(1, prefer=("S", "N")), lz.group("loom", walls, 0.4), lz.group("wool", walls[1:] + walls[:1], 0.6)]
    elif craft == "bench":
        ops = [lz.group("joinery", walls, 0.4), lz.group("staves", walls[1:] + walls[:1], 0.7)]
    else:
        ops = [lz.group("spinning", walls, 0.5), lz.group("wool", walls[1:] + walls[:1], 0.6)]
    ops += [lz.scatter(("Basket", "Stool", "Chest", "Shelf"), _n(rect, 9.0, 1, 2)), ts._small_light(rect, var["wealth"])]
    return ops


def _office_ops(rect, var):
    return [lz.table(("S", "E", "W", "N"), "counting"), lz.group("rolls", ("N", "E", "W"), 0.5),
            _light(var["wealth"], "N", 0.85), lz.scatter(("Chest", "Shelf", "Stool"), _n(rect, 12.0, 1, 2))]


def _byre_ops(rect, var):
    x1, y1, x2, y2 = rect
    long_sides = ("W", "E") if (y2 - y1) >= (x2 - x1) else ("N", "S")
    ops = [lz.windows_max(1, prefer=tuple(s for s in ("N", "S", "W", "E") if s not in long_sides)),
           lz.group("stalls", long_sides + ("N",), 0.35)]
    if min(x2 - x1, y2 - y1) >= 6.0:
        ops.append(lz.group("stalls", long_sides[::-1] + ("N",), 0.6))
    ops += [lz.scatter(("Hay Pile", "Water Bucket", "Hay Rack", "Barrel"), _n(rect, 10.0, 1, 3)),
            lz.light("Lantern" if var["wealth"] != "poor" else "Rushlight Holder", "S", 0.5)]
    return ops


def _stable_ops(rect, var):
    return [lz.windows_max(1), lz.wall("Horse Stall", "N", 0.5), lz.group("hayloft", ("W", "E", "N"), 0.5),
            lz.scatter(("Water Bucket", "Tool Rack", "Barrel"), _n(rect, 10.0, 1, 2)),
            lz.light("Lantern" if var["wealth"] != "poor" else "Rushlight Holder", "S", 0.5)]


def _barn_ops(rect, var):
    return [lz.windows_max(1), lz.group("hayloft", ("N", "W", "E"), 0.4),
            lz.scatter(("Sack Pile", "Crate", "Log Stack", "Barrel", "Tool Rack"), _n(rect, 9.0, 2, 4)),
            ts._small_light(rect, var["wealth"])]


def _dairy_ops(rect, var):
    return [lz.windows_max(1), lz.group("dairy", ("N", "W", "E"), 0.5),
            lz.scatter(("Barrel", "Basket", "Shelf"), _n(rect, 9.0, 1, 2)), ts._small_light(rect, var["wealth"])]


def _hayloft_ops(rect, var):
    return [lz.windows_max(1), lz.group("hayloft", ("N", "W", "E"), 0.4),
            lz.scatter(("Hay Pile", "Sack Pile", "Crate"), _n(rect, 10.0, 1, 3)), ts._small_light(rect, var["wealth"])]


def _yard_ops(rect, var, farm):
    pool = ("Water Butt", "Woodpile", "Barrel", "Log Stack", "Crate") if not farm else \
        ("Water Butt", "Woodpile", "Hay Pile", "Barrel", "Log Stack")
    ops = [lz.free("Well Head", 0.5, 0.55)] if _area(rect) >= 30.0 else []
    return ops + [lz.scatter(pool, _n(rect, 10.0, 2, 4)), lz.light("Lantern", "S", 0.5)]


def _passage_ops(rect, var):
    x1, y1, x2, y2 = rect
    side = "W" if (y2 - y1) >= (x2 - x1) else "N"
    return [lz.light("Rushlight Holder" if var["wealth"] == "poor" else "Lantern", side, 0.5),
            lz.hang("Cloak Pegs", side, 0.25)]


def _stair_ops(rect, var):
    return [lz.light("Rushlight Holder" if var["wealth"] == "poor" else "Lantern", "S", 0.5)]


# ---------------------------------------------------------------------------
# THE PLAN
# ---------------------------------------------------------------------------
def plan_town_house(subcategory, key, w, l, mirror_key=None, town_key=None, wealth=None, lot=None, form=None,
                    headcount=None, cradles=0):
    """The plan of a town house of `subcategory` (HOUSE_KINDS) on a w x l lot (landmark_plans' plan shape, `zones` on
    every room, `what` naming each room's part), or None when the kind has no plan here or the lot is out of range (the
    caller keeps the old kit). Deterministic: every pick is keyed on the town and the lot (`town_key`, `mirror_key`:
    town_hall_plan.lot_key), never on the structure's id. `wealth` the furnishing's tier (None: default_tier); `lot`
    lot_context's {touch_left, touch_right, yard} (None: free-standing); `form` forces one of FORMS (the probe's and
    the bench's; a form the lot does not fit gives None); `headcount` the berths (None: house_berths)."""
    kind = HOUSE_KINDS.get(subcategory)
    if kind is None:
        return None
    w, l = float(w), float(l)
    (mw, ml), (xw, xl) = MIN_LOT[kind], MAX_LOT[kind]
    if w < mw - 1e-6 or l < ml - 1e-6 or w > xw + 1e-6 or l > xl + 1e-6:
        return None
    mkey = str(mirror_key or key)
    vkey = f"{town_key}|{mkey}" if town_key else mkey
    tier = wealth if wealth in th.WEALTH_TIERS else default_tier(kind, subcategory)
    lot = dict(lot or {})
    hc = house_berths(kind, tier, vkey) if headcount is None else max(1, int(headcount))
    fits = forms_for(kind, w, l, tier)
    if form is not None and form not in fits:
        return None
    fits = _sub_fits(subcategory, fits, tier)
    order = [form] if form else [choose_form(kind, w, l, vkey, tier, lot, fits)]
    if not form:
        order += [f for f in fits if f not in order]
    best = None
    for f in order:
        plan = _plan_form(subcategory, kind, key, w, l, hc, mkey, vkey, tier, lot, f, cradles=cradles)
        if plan is None:
            continue
        if not plan["missed"]:
            return plan
        if form:
            return None
        if best is None or len(plan["missed"]) < len(best["missed"]):
            best = plan
    return best


def _leaves(ups, stair):
    """The upper rooms a walk from the stair need not pass through (the leaves of the storey's cheapest door tree):
    the bedrooms go there first, so no chamber is the way to a store loft."""
    rooms = [{"key": f"c{i}", "rect": r, "z": 1} for i, (_wh, r) in enumerate(ups)]
    rooms.append({"key": "st", "rect": stair, "z": 1})
    links, _lost = th._links(rooms, 1, "st", None, (), None)
    deg = {}
    for a, b in links:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    return {int(k[1:]) for k in deg if k != "st" and deg[k] == 1}


def _upper_roles(form, kind, ups, hc, hay=False, ground_beds=0, stair=None):
    """The upper storey's parts: [(where, rect, what)]. The upstairs hall of a jettied house over the street; as many
    bedrooms as the household needs (the parents' and one for each two more), the best-shaped and largest first; the
    rest store lofts (a farm's over its byre a hay loft), a small one before the stair the landing."""
    want = 1 + max(0, (hc - 2 + 1) // 2) - ground_beds
    loft = form in ("cot", "two_cell") or (form == "longhouse")
    out = []
    rest = []
    for wh, r in ups:
        if wh == "front":
            out.append((wh, r, "hall_up" if form == "jettied" else ("chamber" if form == "two_up" else "great")))
            if form != "jettied":
                want -= 1
        else:
            rest.append((wh, r))

    leaf = _leaves(ups, stair) if stair else set()
    idx = {id(t): i for i, t in enumerate(ups)}

    def score(t):
        r = t[1]
        short = min(r[2] - r[0], r[3] - r[1])
        i = next((j for j, u in enumerate(ups) if u[1] == r), -1)
        return (0 if short >= 2.6 else 1, 0 if i in leaf else 1, -_area(r), r[1], r[0])
    rest.sort(key=score)
    first = "loftbed" if loft else ("great" if kind == "big" and form != "two_up" else "chamber")
    for wh, r in rest:
        short = min(r[2] - r[0], r[3] - r[1])
        if want > 0 and (short >= 2.4 or len(rest) == 1):
            what = first if not any(o[2] in ("great", "chamber", "loftbed") for o in out) else (
                "loftbed" if loft else "garret")
            want -= 1
        elif wh == "landing" and _area(r) < 9.0 and len(rest) > 1:
            what = "landing"
        elif hay:
            what = "hayloft"
        else:
            what = "storeloft"
        out.append((wh, r, what))
    if want > 0 and not any(o[2] in _BEDROOMS for o in out):
        # (no room upstairs was shaped for a bed: the largest takes the household's beds all the same)
        cand = [i for i, o in enumerate(out) if o[2] != "hall_up"]
        if cand:
            i = max(cand, key=lambda i: (_area(out[i][1]), -i))
            out[i] = (out[i][0], out[i][1], "loftbed" if loft else "garret")
    return out


def _plan_form(subcategory, kind, key, w, l, hc, mkey, vkey, tier, lot, form, cradles=0):
    """plan_town_house for one form (None when the lot leaves a sliver it cannot be)."""
    var = dict(form_variety(kind, vkey, form), wealth=tier, form=form)
    g = _GEOMETRY[form](w, l, var)
    if g is None or g.get("ups") is None or g.get("stair") is None:
        return None
    for _k, _w, rect in g["cells"]:
        if not _ok(rect):
            return None
    if not _ok(g["stair"]) or any(not _ok(r) for _wh, r in g["ups"]):
        return None
    var["stair_at"] = g["stair_kind"]

    # THE HAND, and the row's party walls (town_shop_plan's rule): the form's feature side is its E; on a corner plot
    # it goes to the open side; a free-standing or a mid-row lot's hand is seeded on the lot
    touch_e, touch_w = bool(lot.get("touch_left")), bool(lot.get("touch_right"))
    if touch_e != touch_w:
        mirrored = touch_e             # (the feature side, E unmirrored, to the open side: W when the E is touched)
    else:
        mirrored = _u(mkey, "mirror") < 0.5
    party_actual = ({"E"} if touch_e else set()) | ({"W"} if touch_w else set())
    party_raw = {({"E": "W", "W": "E"}[s] if mirrored else s) for s in party_actual}

    p = lp._P(subcategory, str(key), hc)
    kit = "stone_timber" if (tier == "rich" and kind == "big") else "timber_frame"
    kinds = {}

    def add(rkey, what, rect, z):
        skind, role, _private = _ROOM[what]
        if z > 0:
            floor = "planks"
        elif what in ("hall", "parlour"):
            floor = _hall_floor(tier) if what == "hall" else "planks"
        else:
            floor = _FLOOR.get(what, "planks")
        p.room(rkey, _NAME[what], rect, z=z, kind=skind, floor=floor, wall="timber",
               windows=(skind not in ("stair", "passage", "courtyard")), kit=kit)
        r = p.rooms[-1]
        r["role"] = role
        r["reserved"] = False
        r["light_name"] = "Rushlight Holder" if tier == "poor" else "Lantern"
        kinds[rkey] = what

    for rkey, what, rect in g["cells"]:
        add(rkey, what, rect, 0)
    add("stairs0", "stairs", g["stair"], 0)
    ups = _upper_roles(form, kind, g["ups"], hc, hay=g["stair_kind"] == "loft_byre",
                        ground_beds=sum(1 for _k, wh, _r in g["cells"] if wh in _BEDROOMS), stair=g["stair"])
    for n, (where, rect, what) in enumerate(ups):
        add(f"u{n}_{what}", what, rect, 1)
    add("stairs1", "stairs", g["stair"], 1)

    # ---- the doors -----------------------------------------------------------------------------------------------
    def weight(k):
        return 25.0 if _ROOM[kinds[k]][2] else 1.0

    links0, lost0 = th._links(p.rooms, 0, g["entry"], None, (), weight)
    links1, lost1 = th._links(p.rooms, 1, "stairs1", None, (), weight)
    for a, b in links0 + links1:
        p.link(a, b)
    p.link("stairs0", "stairs1")
    er = next(r for r in p.rooms if r["key"] == g["entry"])
    fr = er["rect"]
    p.entrance(g["entry"], (0.0 - fr[0]) / (fr[2] - fr[0]))
    plan = p.finish(mirrored)
    # the household's room by day is the HALL (presence_seed reads the role), never a passage the door opens into
    day = next((r["key"] for r in plan["rooms"] if kinds[r["key"]] in ("hall", "hall_up")), g["entry"])
    for r in plan["rooms"]:
        if r["key"] == day:
            r["role"] = "hall"
        elif r["role"] == "hall":
            r["role"] = _ROOM[kinds[r["key"]]][1]

    # ---- the beds: the parents' room first, the rest to the others -------------------------------------------------
    bedrooms = [r["key"] for r in plan["rooms"] if kinds[r["key"]] in _BEDROOMS]
    rank = {"great": 0, "chamber": 1, "bower": 2, "loftbed": 3, "garret": 4}
    bedrooms.sort(key=lambda k: (rank[kinds[k]], k))
    rect_of = {r["key"]: r["rect"] for r in plan["rooms"]}
    beds, hall_beds = deal_beds(hc, bedrooms, rect_of, rect_of[day] if day in rect_of else None,
                                hall_ok=kind != "big")
    caps = {k: bed_room_cap(rect_of[k]) for k in bedrooms}
    ctx = {"kind": kind, "w": w, "l": l, "form": form, "party_raw": party_raw, "beds": beds, "hall_beds": hall_beds,
           "hc": hc, "day": day, "cradles": int(cradles or 0)}
    rooms = _programs(plan, kinds, var, ctx)
    missed = _trial_faults(dict(plan, rooms=rooms), tier, vkey)
    lean = False
    bare = set()
    for _round in range(10):
        if not missed:
            break
        swap = sorted({k for k, _n in missed if kinds.get(k) in _HUMBLER})
        strip = sorted({k for k, _n in missed if kinds.get(k) in _STRIPPABLE} - bare)
        moved = _rebed(missed, kinds, beds, caps, doors=False)
        if hall_beds and any(k == day and isinstance(m, str) and ("Bed" in m or "Pallet" in m or "Cot" in m
                                                                  or m.startswith("bed x")) for k, m in missed):
            # the hall's bed by the fire found no wall, or none can come up to it: given up to the bedroll
            hall_beds = 0
            ctx["hall_beds"] = 0
            moved = True
        # a one-bed room still in the way (a loft that is the way to another): it becomes a store loft and its bed
        # goes to another bedroom with room, or is given up to the first visit's bedroll
        way = sorted({k for k, m in missed if k in beds and beds[k] <= 1 and len(beds) > 1
                      and isinstance(m, str) and (m.startswith("door ") or m == "a piece in a doorway")})
        if moved:
            pass
        elif swap:
            for k in swap:
                kinds[k] = _HUMBLER[kinds[k]]
        elif not lean:
            # SHED THE CLUTTER first: a chest or a washbasin in the way goes before a bed does
            lean = True
        elif _rebed(missed, kinds, beds, caps, doors=True):
            pass
        elif way:
            k = way[0]
            n = beds.pop(k)
            caps.pop(k, None)
            kinds[k] = "storeloft" if k.startswith("u") else "store"
            for o in sorted(beds):
                if n > 0 and beds[o] < caps.get(o, 0):
                    beds[o] += 1
                    n -= 1
        elif strip:
            bare |= set(strip)
        else:
            break
        rooms = _programs(plan, kinds, var, ctx, lean=lean, bare=bare)
        missed = _trial_faults(dict(plan, rooms=rooms), tier, vkey)
    laid = sum(beds.values()) + hall_beds
    return dict(plan, rooms=rooms, capacity=laid, headcount=laid, berths=hc, house_plan=HOUSE_PLAN_VERSION,
                house_kind=kind,
                form=form, unreachable=sorted(lost0 + lost1), variety=var, lot=lot, missed=missed, beds=dict(beds),
                day_room=day)


def bed_room_cap(rect):
    """The beds a room holds with a way between them: one for every 5.5 m2 of floor, one at the least; a room under
    3.2 m across (its doors take the long walls) holds one."""
    if min(rect[2] - rect[0], rect[3] - rect[1]) < 3.2:
        return 1
    return max(1, int(_area(rect) / 5.5))


def deal_beds(hc, bedrooms, rect_of, hall_rect, hall_ok=True):
    """The household's beds dealt to the bedrooms (the parents' two first, then the others in turn, each up to what it
    holds); what no bedroom holds goes to the hall, by the fire (a one-room cottage's way), up to what it holds beside
    its board. Returns ({room key: beds}, beds in the hall)."""
    beds = {k: 0 for k in bedrooms}
    cap = {k: bed_room_cap(rect_of[k]) for k in bedrooms}
    left = hc
    if bedrooms:
        first = min(2 if hc >= 2 else 1, cap[bedrooms[0]], left)
        beds[bedrooms[0]] = first
        left -= first
        others = bedrooms[1:]
        i = 0
        while left > 0 and any(beds[k] < cap[k] for k in others):
            k = others[i % len(others)]
            i += 1
            if beds[k] < cap[k]:
                beds[k] += 1
                left -= 1
        while left > 0 and beds[bedrooms[0]] < cap[bedrooms[0]]:
            beds[bedrooms[0]] += 1
            left -= 1
    hall_beds = 0
    if left > 0 and hall_rect is not None and hall_ok and min(hall_rect[2] - hall_rect[0],
                                                              hall_rect[3] - hall_rect[1]) >= 4.2:
        hall_beds = min(left, max(0, int(_area(hall_rect) / 9.0) - 1))
    return beds, hall_beds


def _rebed(missed, kinds, beds, caps, doors=False):
    """A bedroom whose beds found no wall, or whose bed a walker cannot come up to, gives that bed to another bedroom
    with room for it, else gives it up (the household's bedroll is laid on the first visit): True when a bed moved."""
    short = {}
    for k, m in missed:
        if k not in beds or not isinstance(m, str):
            continue
        if m.startswith("bed x"):
            short[k] = short.get(k, 0) + int(m[5:])
        elif (m.endswith("out of reach") or m.endswith("off its wall")) and m.split(" o")[0] in (
                "Bed", "Cot", "Straw Pallet", "Bedroll"):
            short[k] = short.get(k, 0) + 1
        elif doors and (m.startswith("door ") or m == "a piece in a doorway") and beds.get(k, 0) > 1:
            short[k] = max(short.get(k, 0), 1)          # (a bed fewer leaves the way through the room)
    moved = False
    faulty = {kk for kk, _m in missed}
    for k, n in sorted(short.items()):
        n = min(n, beds[k] - 1) if beds[k] > 1 else 0
        if n <= 0:
            continue
        beds[k] -= n
        caps[k] = beds[k]
        for o in sorted(beds):
            if n <= 0:
                break
            if o == k or o in faulty:
                continue
            take = min(n, caps[o] - beds[o])
            if take > 0:
                beds[o] += take
                n -= take
        moved = True
    return moved


# a room whose pieces found no place, and the humbler part it takes instead
_HUMBLER = {"parlour": "store", "office": "store", "workroom": "store", "brewhouse": "store", "dairy": "store",
            "kitchen": "store", "stable": "barn", "closet": "store"}
_STRIPPABLE = ("store", "buttery", "pantry", "storeloft", "hayloft", "barn", "landing", "lobby", "screens", "cross",
               "yard", "closet")


def _lot_sides(rect, w, l):
    return ts._lot_sides(rect, w, l)


def _programs(plan, kinds, var, ctx, lean=False, bare=()):
    """Every room of the finished plan given its part's zones program (unmirrored, turned with a mirrored plan), its
    party walls, its void walls and -- a part the fit swapped -- its name, style and role."""
    w, l = ctx["w"], ctx["l"]
    cooks_elsewhere = any(w_ == "kitchen" for w_ in kinds.values())
    cradles_left = int(ctx.get("cradles", 0) or 0)
    rooms = []
    for r in plan["rooms"]:
        what = kinds[r["key"]]
        rect0 = r["rect"]
        if plan["mirrored"]:
            rect0 = (-rect0[2], rect0[1], -rect0[0], rect0[3])
        lsides = _lot_sides(rect0, w, l)
        party = [s for s in ("E", "W") if s in ctx["party_raw"] and s in lsides]
        outer = ts._outer(rect0, w, l, party)
        void = []
        if r["z"] > 0:
            # an upper room's side that is not the house's outer wall looks down into a room open to its roof (the
            # hall, the byre) or is a partition: neither a window nor a fire there (landmark_zones `void`)
            void = [s for s in ("S", "N", "W", "E") if s not in lsides]
        if what == "hall":
            cooks = not cooks_elsewhere
            hctx = dict(ctx, hall_beds=ctx["hall_beds"] if r["key"] == ctx["day"] else 0, lsides=lsides)
            ops = _hall_ops(rect0, var, hctx, cooks, outer)
        elif what == "hall_up":
            ops = _hall_ops(rect0, var, dict(ctx, hall_beds=0), False, outer or ("S",))
        elif what == "parlour":
            ops = _parlour_ops(rect0, var, ctx)
        elif what in _BEDROOMS:
            n = ctx["beds"].get(r["key"], 0)
            ops = _bed_ops(rect0, var, n, chest=what in ("great", "chamber", "bower"),
                           loft=what in ("loftbed", "garret") and r["z"] > 0) if n > 0 else \
                [lz.scatter(("Chest", "Stool", "Shelf"), _n(rect0, 9.0, 1, 2)), ts._small_light(rect0, var["wealth"])]
            if n > 0 and cradles_left > 0:
                ops.append(lz.wall("Cradle", "S", 0.35))
                cradles_left -= 1
        elif what == "kitchen":
            ops = _kitchen_ops(rect0, var, outer)
        elif what == "brewhouse":
            ops = [lz.group("casks", ("N", "W", "E"), 0.4), lz.free("Cauldron", 0.5, 0.5),
                   lz.scatter(("Barrel", "Beer Barrel", "Sack Pile"), _n(rect0, 8.0, 1, 3)),
                   ts._small_light(rect0, var["wealth"])]
        elif what in ("buttery", "pantry"):
            ops = _store_ops(rect0, var, buttery=what == "buttery")
        elif what in ("store", "closet"):
            ops = _store_ops(rect0, var)
        elif what == "storeloft":
            ops = ts._loft_ops(rect0, var)
        elif what == "hayloft":
            ops = _hayloft_ops(rect0, var)
        elif what == "workroom":
            ops = _workroom_ops(rect0, var, outer)
        elif what == "office":
            ops = _office_ops(rect0, var)
        elif what == "byre":
            ops = _byre_ops(rect0, var)
        elif what == "stable":
            ops = _stable_ops(rect0, var)
        elif what == "barn":
            ops = _barn_ops(rect0, var)
        elif what == "dairy":
            ops = _dairy_ops(rect0, var)
        elif what == "yard":
            ops = _yard_ops(rect0, var, ctx["kind"] == "farm")
        elif what in ("screens", "cross", "lobby", "landing"):
            ops = _passage_ops(rect0, var)
        elif what == "stairs":
            ops = _stair_ops(rect0, var)
        else:
            ops = []
        if plan["mirrored"]:
            ops = [lz.mirror_op(op) for op in ops]
            party = [lz.SWAP[s] for s in party]
            void = [lz.SWAP[s] for s in void]
        if lean:
            ops = [op for op in ops if op["op"] != "scatter"]
        if r["key"] in bare:
            ops = [op for op in ops if op["op"] in ("light", "windows_max")]
        room = dict(r, zones={"ops": ops}, dress=[], what=what, true_doors=True)
        skind, role, _private = _ROOM[what]
        if skind != r["kind"]:
            room.update(name=_NAME[what], kind=skind, role=role if r["role"] != "hall" else "hall",
                        style=dict(r["style"], kind=skind, floor=_FLOOR.get(what, r["style"].get("floor"))))
        if party:
            room["party"] = sorted(set(party))
        if void:
            room["void"] = sorted(set(void))
        rooms.append(room)
    return rooms


def _trial_faults(plan, tier, seed):
    """[(room key, what)] the plan's furnishing gets wrong on a dry emission (the very fitter and draws the emission
    uses): an essential piece with no place (a fire, a board, a bed), a door no one can walk to round the furniture, a
    piece in a doorway, the hall's fire or a bed a walker cannot come up to."""
    nodes, edges = [], []
    made = lp.emit_landmark_interior(plan, nodes, edges, "trial", 0.0, 0.0, 0.0, 0.0, None, occupant=None,
                                     wealth=tier, seed_key=seed)
    faults = list(made["essential"])
    pieces = ts._pieces_by_room(plan, nodes, edges)
    for z in (0, 1):
        lost, seen, grid = walk(plan, pieces, z)
        for a, b in lost:
            faults += [(k, f"door {a}-{b}") for k in (a, b) if k in pieces]
        if seen is None:
            continue
        for r in plan["rooms"]:
            if r["z"] != z:
                continue
            for name, x, y, f, hung in pieces[r["key"]]:
                if hung or name not in _REACH:
                    continue
                if not reached(name, x, y, f, seen, grid, _REACH[name]):
                    faults.append((r["key"], f"{name} out of reach"))
    faults += [(k, "a piece in a doorway") for k in ts._doorway_blocked(plan, pieces)]
    # a bed the step-down stood out on the floor (no wall left for it) is no bed: it goes to another room, or is given up
    from db import room_catalog as rc
    for r in plan["rooms"]:
        room = None
        for name, x, y, f, hung in pieces[r["key"]]:
            if name not in ("Bed", "Cot", "Straw Pallet", "Bedroll") or hung:
                continue
            room = room or lz._Room(r, plan["rooms"], plan["entrance"], [], "trial")
            gap = room.backed_gap(lz.foot(name, x, y, f))
            if gap is None or gap > rc.WALL_CLEAR + 0.1:
                faults.append((r["key"], f"{name} off its wall"))
    return faults


# what the household must be able to come up to, and how near: a bed's side, the fire past the bench or the stool
# before it, the board past its benches
_REACH = {"Hearth": 1.2, "Bed": 0.45, "Cot": 0.45, "Straw Pallet": 0.45, "Bedroll": 0.45, "Table": 0.95}


def walk(plan, pieces, z, step=0.1):
    """town_shop_plan.walk_lost's walk, keeping what it reached: (lost doors, the reached cells, (x0, y0, step))."""
    from collections import deque
    from db.castle_grammar import doors as castle_doors
    rooms = [r for r in plan["rooms"] if r["z"] == z]
    if not rooms:
        return [], None, None
    by = {r["key"]: r for r in plan["rooms"]}
    shapes = {r["key"]: ts._floor(pieces[r["key"]]) for r in rooms}
    doors = []
    for a, b in plan["links"]:
        ra, rb = by[a], by[b]
        if ra["z"] != z or rb["z"] != z:
            continue
        e = lp._shared_edge(ra["rect"], rb["rect"])
        horiz = abs(ra["rect"][3] - rb["rect"][1]) < 1e-6 or abs(ra["rect"][1] - rb["rect"][3]) < 1e-6
        doors.append((a, b, e[0], e[1], lp._door_kind(ra, rb, e[2], plan["door_opts"].get((a, b))), horiz))
    if z == 0:
        ent = plan["entrance"]
        doors.append((None, ent["room"], ent["x"], ent["y"], "normal", True))
    xs = [v for r in rooms for v in (r["rect"][0], r["rect"][2])]
    ys = [v for r in rooms for v in (r["rect"][1], r["rect"][3])]
    x0, y0 = min(xs) - 1.0, min(ys) - 1.0
    nx, ny = int((max(xs) + 1.0 - x0) / step) + 1, int((max(ys) + 1.0 - y0) / step) + 1
    inset = ts._WALL + ts._BODY
    memo = {}
    # each piece with the radius of a disc holding it and the walker (a cheap test before the exact one)
    near = {k: [(sh, sh.cx, sh.cy, (sh.r if sh.r is not None else math.hypot(sh.hd, sh.hw)) + ts._BODY + 1e-6)
                for sh in v] for k, v in shapes.items()}

    def blocked(k, x, y):
        for sh, cx, cy, rr in near[k]:
            if abs(x - cx) <= rr and abs(y - cy) <= rr and ts._in(sh, x, y, ts._BODY):
                return True
        return False

    def ok(i, j):
        if (i, j) in memo:
            return memo[(i, j)]
        x, y = x0 + i * step, y0 + j * step
        res = False
        for r in rooms:
            rx1, ry1, rx2, ry2 = r["rect"]
            if rx1 + inset <= x <= rx2 - inset and ry1 + inset <= y <= ry2 - inset:
                res = not blocked(r["key"], x, y)
                break
        if not res:
            for a, b, dx, dy, kind, horiz in doors:
                along, across = (x - dx, y - dy) if horiz else (y - dy, x - dx)
                if abs(along) <= castle_doors.half_w(kind) - 0.12 and abs(across) <= inset + step:
                    res = not any(blocked(k, x, y) for k in (a, b) if k)
                    break
        memo[(i, j)] = res
        return res

    def cell(x, y):
        return int(round((x - x0) / step)), int(round((y - y0) / step))

    if z == 0:
        start_room = by[plan["entrance"]["room"]]
        starts = [cell(plan["entrance"]["x"], plan["entrance"]["y"] + inset + 0.15)]
    else:
        start_room = next(r for r in rooms if r["what"] == "stairs")
        sx1, sy1, sx2, sy2 = start_room["rect"]
        starts = [(i, j) for i in range(nx) for j in range(ny)
                  if sx1 < x0 + i * step < sx2 and sy1 < y0 + j * step < sy2]
    starts = [c for c in starts if ok(*c)][:1]
    if not starts:
        return [("start", start_room["key"])], set(), (x0, y0, step)
    seen = set(starts)
    q = deque(starts)
    while q:
        i, j = q.popleft()
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (i + di, j + dj)
            if 0 <= n[0] < nx and 0 <= n[1] < ny and n not in seen and ok(*n):
                seen.add(n)
                q.append(n)
    lost = []
    for a, b, dx, dy, _k, _h in doors:
        c = cell(dx, dy)
        if not any((c[0] + di, c[1] + dj) in seen for di in range(-2, 3) for dj in range(-2, 3)):
            lost.append((a or "street", b))
    return lost, seen, (x0, y0, step)


def reached(name, x, y, facing, seen, grid, reach=0.45):
    """A walker can come up to the piece: a reached cell within `reach` of its footprint's edge."""
    x0, y0, step = grid
    s = lz.foot(name, x, y, facing)
    rad = (s.r if s.r is not None else max(s.hd, s.hw)) + reach + 0.3
    i0, i1 = int((x - rad - x0) / step), int((x + rad - x0) / step) + 1
    j0, j1 = int((y - rad - y0) / step), int((y + rad - y0) / step) + 1
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            if (i, j) in seen and ts._in(s, x0 + i * step, y0 + j * step, reach):
                return True
    return False


def emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle, elevation, parent_id,
         wealth=None, lot=None, cradles=0):
    """generate_house_interior's house branch: the plan emitted into new_nodes / new_edges (landmark_plans' emitter).
    Returns the emitter's summary (with the `form`), or None when this kind has no plan here or the lot is out of range
    (the caller keeps its own kit). `parent_id` is the town: the form, the arrangement and the furnishing's draws are
    keyed on it and the lot, never on the structure's uuid, so the forge's raise of a starting-county house, the lazy
    raise and the fill of a hollow one make the same interior. `lot` (lot_context, the v2 town's raise) reads the row
    and makes the furnishing the house's own means (house_means); without it the town's tier furnishes it."""
    kind = HOUSE_KINDS.get(subcategory)
    if kind is None:
        return None
    lk = th.lot_key(local_x, local_y)
    vkey = f"{parent_id}|{lk}" if parent_id else lk
    tier = wealth if wealth in th.WEALTH_TIERS else None
    if lot is not None:
        tier = house_means(kind, tier or default_tier(kind, subcategory), float(w), float(l), vkey)
    plan = plan_town_house(subcategory, structure_id, w, l, mirror_key=lk, town_key=parent_id or None, wealth=tier,
                           lot=lot, cradles=cradles)
    if plan is None:
        return None
    issues = lp.validate_plan(plan)
    if issues:
        print(f"[town_house] WARNING {subcategory} ({structure_id}): {'; '.join(issues)}")
    start = len(new_nodes)
    made = lp.emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x), float(local_y),
                                     float(angle or 0.0), float(elevation or 0.0), parent_id,
                                     occupant=None, wealth=plan["variety"]["wealth"], seed_key=vkey)
    for n in new_nodes[start:]:
        if n.get("type") == "Room":
            n["blob"]["house_plan"] = HOUSE_PLAN_VERSION
            n["blob"]["house_form"] = plan["form"]
    made["form"] = plan["form"]
    return made
