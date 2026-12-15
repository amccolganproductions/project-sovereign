"""THE TOWN SHOPS (Living Towns, 2026-11-12): a town's working shops -- the smith, the baker, the tailor, the draper and
the mercer, the weaver, the tanner, the cooper and the carpenter, the apothecary (the "Alchemist" lot), the goldsmith
(the "Jeweler" lot) -- laid out on the POI interiors engine (db/landmark_plans.py: the plan builder, the deterministic
ids, the emitter; db/landmark_zones.py: the zones furnishing on room_catalog.Fitter), the way db/town_hall_plan.py lays
out the reeve's hall, instead of poi_generator's generic box (a "Workshop" across the front with one counter or bench,
a "Storage Room", an "Upper Living quarters" and a "Private Study"; the smith's "Forge Hall" over a third of the lot).

The user (11-12, after the redesigned shop panel): "I reckon the shop models themselves needs a revamp though too";
(11-09) town interiors are "in need of a serious update ... definitely not release ready".

  ground floor  the SHOP off the street door, across the front of the lot: the COUNTER (what the trade path clicks:
                InteriorTier offers "See the wares" on a shop's counter, else its workbench, else its desk), stood a
                keeper's width off its wall, the wares of the trade on show round it (racks of tools and blades, the
                loaves in their baskets, bolts of cloth on shelves and cloaks on pegs, casks, hides on their frames,
                the cabinet of simples, the strongbox). Behind it the WORK ROOM, the trade's fire on an outer wall (the
                forge with its anvil and quench tub, the bread ovens, the still over its brazier) or its benches and
                looms. Beside the work room the STAIRS and the trade's STORE (the iron, the flour, the stock, the
                wool, the hides, the staves, the timber, the strong room). A long lot has more rooms behind: a
                kitchen, a second store, the tanner's yard; a wide one a counting room beside the shop.
  upper floor   the keeper's living rooms: the SOLAR over the shop (the household's fire, its table under the window,
                its cupboard), the master's CHAMBER over the work room, an apprentice's GARRET where the house has a
                second soul, and store lofts (the tanner's drying loft) over the rest. Beds = the household's
                headcount (placeholder_generator.OCCUPATIONS), every one against a wall.

THE LOT DECIDES THE SIZE (as the hall's): the plan TILES the layout lot (w x l) exactly and its front door is the
town's own (0, -l/2), the middle of the front face, opening into the shop. Every room is cut to what it holds: the
upper floor over the work room is split in two before it becomes an empty barn.

EACH SHOP ITS OWN (as each town its own hall): the hand of the plan (the stair side) is keyed on the LOT; the depth of
the shop, the counter's wall, the fire's place on its wall, the order of the back rooms and of the wares are keyed on the
TOWN and the lot together, so two bakeries of one town differ and the same shop is the same however often it is raised;
the furnishing is richer or poorer by the town's wealth (town_hall_plan.town_wealth: the county's wealth figure).

WHO READS WHAT. presence_seed puts the household by day in the room whose role is `hall` -- the shop (landmark_plans._P
.finish gives it to the entrance room), so the keeper stands in his shop -- and by night in the bed sleep_assign deals
(the chamber and the garret hold every bed). trade_engine._master_of finds the master LOCATED_IN the structure or one of
its rooms (CONTAINS*1..2): every room is the structure's. The shop's blob (its till, its stock, the holy-day shutters)
is the structure's, never a room's, so the clothes, commission and stall flows are untouched.

P8 (2026-11-14): the one skeleton above is now one of five FORMS (see THE FORMS below): the burgage house with its
side passage, the side-entry house, the poor stall-house with its loft, the yard workshop and the merchant townhouse,
chosen by the lot and the trade and fitted by a trial furnishing (_trial_faults) that sheds clutter, takes a humbler
part or a smaller set piece, or gives the form up, rather than block a door or the counter. The keeper's hands stand
at the `work_room` by day (presence_seed). A stored interior is never re-planned.

OLD WORLDS. Only a shop raised from now on is planned here (generate_house_interior's callers raise a town's buildings
with their rooms, and ensure_structure_interior fills a hollow one): a shop whose rooms already stand keeps them. A world
gets the new shops in the towns it has not yet raised, or by a reroll.
"""

import math

from db import landmark_plans as lp
from db import landmark_zones as lz
from db import town_hall_plan as th
from db.castle_grammar import doors as castle_doors
from db.siting import unit as _unit

# the charter subcategory -> the trade whose plan it takes
SHOP_KINDS = {
    "Blacksmith": "smith", "Smithy": "smith", "Bakery": "baker", "Tailor": "tailor", "Draper": "draper",
    "Mercer": "mercer", "Weaver": "weaver", "Tanner": "tanner", "Cooper": "cooper", "Carpenter": "carpenter",
    "Alchemist": "apothecary", "Jeweler": "jeweler",
    "Barber-Surgeon": "barber", "Scribe": "scribe", "Fletcher": "fletcher",
    "Glassblower": "glass", "Potter": "potter", "Brewery": "brewer",
}
SHOP_PLAN_VERSION = 2            # written on every Room blob (`shop_plan`): 1 the look branch's one skeleton, 2 the
                                 # FORMS (P8, 2026-11-14; the form itself is on the blob as `shop_form`)

MIN_LOT = (4.8, 7.5)             # below this the old kit keeps it (the charter's least shop lot is 5 x 8)
FRONT_MAX_W = 10.5               # a shop front wider than this gives the rest of the front to a side room
DOOR_MARGIN = 1.3                # the front door's least distance from the shop's side wall
STAIR_LEN = 3.6                  # the stair room's length along the lot
BACK_MOST = 8.5                  # a back row's most depth (a long lot gets more rows, never a barn)
MAIN_MOST = 9.5                  # a main column's most width (a wide lot gets two work rooms side by side)
UPPER_SPLIT_AREA = 20.0          # an upper room over this is cut in two (a chamber and a garret or a loft)


def _u(key, tag):
    return _unit(f"{key}|{tag}")


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _n(rect, per, lo=1, hi=6):
    return max(lo, min(hi, int(_area(rect) / per)))


def headcount_of(subcategory):
    """The household a shop is staffed with (placeholder_generator.OCCUPATIONS: the master and his apprentice or hands):
    the beds the plan lays."""
    from db.placeholder_generator import OCCUPATIONS
    return int(OCCUPATIONS.get(subcategory, ("Keeper", 1))[1])


# ---------------------------------------------------------------------------
# THE TRADES: what each one's rooms are called, and what fills a long lot's back rows (in an order fixed per shop)
# ---------------------------------------------------------------------------
TRADES = {
    #             work room        store            the front's side room   the back rows' filler
    "smith":      ("Forge", "Iron Store", "Counting Room", ("coal", "kitchen", "store")),
    "baker":      ("Bakehouse", "Flour Store", "Counting Room", ("kitchen", "store", "store")),
    "tailor":     ("Workroom", "Stock Room", "Counting Room", ("kitchen", "store")),
    "draper":     ("Cutting Room", "Stock Room", "Counting Room", ("store", "kitchen")),
    "mercer":     ("Counting House", "Stock Room", "Counting Room", ("store", "kitchen")),
    "weaver":     ("Loom Room", "Wool Store", "Counting Room", ("looms", "kitchen", "store")),
    "tanner":     ("Beamhouse", "Hide Store", "Counting Room", ("kitchen", "tanyard", "store", "store")),
    "cooper":     ("Cooperage", "Stave Store", "Counting Room", ("store", "kitchen")),
    "carpenter":  ("Workshop", "Timber Store", "Counting Room", ("timberyard", "kitchen", "store")),
    "apothecary": ("Stillroom", "Store Room", "Counting Room", ("kitchen", "store")),
    "jeweler":    ("Workshop", "Strong Room", "Counting Room", ("kitchen", "store")),
    "barber":     ("Surgical Chamber", "Supply Store", "Counting Room", ("kitchen", "store")),
    "scribe":     ("Scriptorium", "Parchment Store", "Counting Room", ("kitchen", "store")),
    "fletcher":   ("Fletching Shop", "Timber Store", "Counting Room", ("kitchen", "store")),
    "glass":      ("Glasshouse", "Sand & Ash Store", "Counting Room", ("coal", "kitchen", "store")),
    "potter":     ("Kiln Room", "Clay Store", "Counting Room", ("kitchen", "store")),
    "brewer":     ("Brewhouse", "Cask Store", "Counting Room", ("kitchen", "store", "store")),
}
# the wares on show in the shop, in their order of importance (a poor shop shows the first, a rich one all three)
WARES = {
    "smith": ("smith_wares", "iron", "staves"),
    "baker": ("bread", "flour", "bread"),
    "tailor": ("bolts", "garments", "bolts"),
    "draper": ("bolts_wide", "bolts", "garments"),
    "mercer": ("bolts", "bolts_wide", "garments"),
    "weaver": ("bolts", "wool", "spinning"),
    "tanner": ("hides", "hides", "bolts"),
    "cooper": ("casks", "casks", "staves"),
    "carpenter": ("joinery_goods", "staves", "joinery"),
    "apothecary": ("simples", "simples", "bolts"),
    "jeweler": ("strongbox", "bolts", "strongbox"),
    "barber": ("simples", "bolts", "simples"),
    "scribe": ("rolls", "bolts", "rolls"),
    "fletcher": ("staves", "smith_wares", "staves"),
    "glass": ("strongbox", "casks", "bolts"),
    "potter": ("bread", "casks", "staves"),
    "brewer": ("casks", "bread", "staves"),
}
# the single pieces scattered round a shop, by trade (catalogue names only)
SHOP_SCATTER = {
    "smith": ("Crate", "Barrel", "Chest", "Crate Stack"),
    "baker": ("Basket", "Sack Pile", "Basket", "Shelf"),
    "tailor": ("Chest", "Basket", "Stool", "Cupboard"),
    "draper": ("Chest", "Crate Stack", "Basket", "Cupboard"),
    "mercer": ("Chest", "Cupboard", "Chest", "Basket"),
    "weaver": ("Basket", "Sack Pile", "Chest", "Stool"),
    "tanner": ("Chest", "Barrel", "Crate", "Basket"),
    "cooper": ("Barrel", "Beer Barrel", "Crate", "Barrel"),
    "carpenter": ("Chest", "Crate Stack", "Stool", "Bench"),
    "apothecary": ("Basket", "Shelf", "Chest", "Stool"),
    "jeweler": ("Chest", "Cupboard", "Stool", "Shelf"),
    "barber": ("Basket", "Shelf", "Chest", "Stool"),
    "scribe": ("Chest", "Shelf", "Stool", "Basket"),
    "fletcher": ("Crate", "Barrel", "Basket", "Stool"),
    "glass": ("Crate", "Barrel", "Basket", "Shelf"),
    "potter": ("Barrel", "Crate", "Basket", "Sack Pile"),
    "brewer": ("Beer Barrel", "Barrel", "Crate", "Sack Pile"),
}
# a rich shop's hanging, by trade (the mercer's fine cloth on show, the draper's)
RICH_HANG = {"mercer": "Tapestry", "draper": "Tapestry", "tailor": "Cloak Pegs", "jeweler": "Tapestry",
             "apothecary": "Herb Bundle", "tanner": "Stretched Pelt Frame",
             "barber": "Herb Bundle", "scribe": "Tapestry"}
_LIGHTS = {"poor": "Rushlight Holder", "middling": "Candle Stand", "rich": "Candle Stand"}
# what stands behind the counter (the wares at the keeper's back): a shelf, but the apothecary's cabinet of simples
# and the carpenter's and the smith's tools on their rack
_COUNTER = {"apothecary": "counter_cabinet", "carpenter": "counter_rack", "smith": "counter_rack",
            "barber": "counter_cabinet", "fletcher": "counter_rack"}


# ---------------------------------------------------------------------------
# EACH SHOP ITS OWN
# ---------------------------------------------------------------------------
def shop_variety(trade, key, wealth="middling"):
    """What makes THIS shop its own (pure, stable per `key`, the town and the lot): {"front_f" (the shop's depth, a
    share of the lot), "counter" (its wall: W | E | N, unmirrored), "fire_t" (the fire's place along its wall), "fill"
    (the back rows' order), "wares" (the wares' order past the first), "wealth"}."""
    tier = wealth if wealth in th.WEALTH_TIERS else "middling"
    fill = TRADES[trade][3]
    wares = WARES[trade]
    return {"front_f": th._pick((0.36, 0.4, 0.44), key, "front_f"),
            "counter": th._pick(("W", "E", "N"), key, "counter"),
            "fire_t": th._pick((0.3, 0.5, 0.7), key, "fire_t"),
            "fill": th._shuffled(fill, key, "fill"),
            "wares": wares[:1] + th._shuffled(wares[1:], key, "wares"),
            "wealth": tier}


# ---------------------------------------------------------------------------
# THE PROGRAMS (landmark_zones ops), written for the UNMIRRORED plan: the shop across the front (S, the street door in
# its middle), the work room behind it against the WEST wall, the stair and the store in a column on the EAST. A
# mirrored plan's are turned by lz.mirror_op.
# ---------------------------------------------------------------------------
def _light(tier, side="S", t=0.5):
    return lz.light(_LIGHTS[tier], side, t)


def _shop_ops(trade, rect, v, side_room):
    tier = v["wealth"]
    cs = v["counter"]
    if side_room and cs == "E":
        cs = "W"                         # (the east wall is the side room's partition: the counter keeps an outer wall)
    walls = ("W", "N") if side_room else ("W", "E", "N")
    others = tuple(s for s in walls if s != cs)
    # THE SHOP WINDOW is on the street (the S wall, either hand of the door): the side walls are kept for the counter
    # and the wares, which a window's span would otherwise take (the first sweep shed the apothecary's cabinets so)
    ctr_gid = _COUNTER.get(trade, "counter") if tier != "poor" else "counter_bare"
    ctr_op = (lz.group(ctr_gid, ("N",), 0.73, slide=0.5)
              if (trade == "barber" and (rect[3] - rect[1]) < 3.6 and not side_room)
              else lz.group(ctr_gid, (cs,) + others, 0.5, slide=2.0))
    ops = [lz.windows_max(2, prefer=("S",)), ctr_op]
    if trade == "barber":
        ops.append(lz.group("barber_chair", others + (cs,), 0.5, slide=2.0))
    n = {"poor": 1, "middling": 2, "rich": 3}[tier]
    n = min(n, max(1, int(_area(rect) / 9.0)))
    for i, gid in enumerate(v["wares"][:n]):
        sides = others[i % len(others):] + others[:i % len(others)] + (cs,)
        ops.append(lz.group(gid, sides, 0.5 if i else 0.4, slide=2.4))
    if tier != "poor":
        # the shop's tally of what is owed it, on the wall
        ops.append(lz.hang("Tally Board", others[-1], 0.75))
    if tier == "rich" and trade in RICH_HANG:
        ops.append(lz.hang(RICH_HANG[trade], others[0], 0.6))
    ops.append(lz.scatter(SHOP_SCATTER[trade], _n(rect, 10.0, 2, 3), ("N",) + walls))
    ops.append(_light(tier, others[-1], 0.85))
    if tier == "rich":
        ops.append(lz.light("Wall Sconce", others[0], 0.8))
    return ops


def _work_ops(trade, rect, v, outer):
    """The work room. `outer`: its exterior walls (unmirrored), the fire's first."""
    tier = v["wealth"]
    big = _area(rect) >= 26.0
    inner = tuple(s for s in ("N", "E", "W", "S") if s not in outer)
    walls = tuple(outer) + inner
    ft = v["fire_t"]
    if trade == "smith":
        ops = [lz.hearth(outer, ft, vignette="forge", now=4), lz.group("smith_tools", inner + tuple(outer), 0.5),
               lz.wall("Workbench", inner[0] if inner else "N", 0.5),
               lz.scatter(("Barrel", "Crate", "Water Butt", "Charcoal Bin", "Iron Rack"), _n(rect, 10.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "baker":
        ops = [lz.hearth(outer, ft, vignette="ovens" if (tier == "rich" or big) else "oven", now=3),
               lz.group("dough", walls, 0.5), lz.group("flour", inner + tuple(outer), 0.6),
               lz.scatter(("Basket", "Shelf", "Sack", "Barrel"), _n(rect, 10.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "tailor":
        ops = [lz.group("tailor_board", tuple(outer) + inner, 0.5), lz.group("bolts", inner + tuple(outer), 0.5),
               lz.group("garments", walls, 0.7)]
        if big:
            # the cutting board down the middle of a big workroom, its length along the room, a stool at it (look
            # bench round 3: the long workroom stood empty but for its walls)
            x1, y1, x2, y2 = rect
            face = (1.0, 0.0) if (y2 - y1) >= (x2 - x1) else (0.0, 1.0)
            ops += [lz.free("Refectory Table", 0.55, 0.55, face),
                    lz.near("Stool", "Refectory Table", -0.95 * face[0], -0.95 * face[1])]
        ops += [lz.scatter(("Basket", "Chest", "Stool", "Spinning Wheel"), _n(rect, 9.0, 1, 3), walls),
                _light(tier, "S", 0.3)]
    elif trade == "draper":
        # (the long cutting table in a room that takes it, else the cutter's board under the window)
        cut = ("cutting" if (_area(rect) >= 16.0 and min(rect[2] - rect[0], rect[3] - rect[1]) >= 3.4)
               and not v.get("small_set") else "tailor_board")
        ops = [lz.group(cut, tuple(outer) + inner, 0.5), lz.group("bolts_wide", inner + tuple(outer), 0.5),
               lz.group("garments", walls, 0.75),
               lz.scatter(("Crate Stack", "Chest", "Basket", "Shelf"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "mercer":
        ops = [lz.table(tuple(outer) + inner, "counting"), lz.group("bolts", inner + tuple(outer), 0.5),
               lz.wall("Cupboard", inner[0] if inner else "N", 0.7), lz.hang("Tally Board", walls[-1], 0.5),
               lz.scatter(("Chest", "Chest", "Crate Stack", "Shelf"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "weaver":
        # (one window, or two in a big room, on the walls the looms do not want: a window's span takes the long wall
        # a 1.6 m loom stands on, and the loom was missed)
        ops = [lz.windows_max(2 if big else 1, prefer=("N", "S", "E")), lz.group("loom", tuple(outer) + inner, 0.35)]
        if big or tier == "rich":
            ops.append(lz.group("loom", tuple(outer) + inner, 0.75))
        ops += [lz.group("spinning", inner + tuple(outer), 0.5), lz.group("wool", walls, 0.8),
                lz.scatter(("Basket", "Shelf", "Stool"), _n(rect, 10.0, 1, 2), walls), _light(tier, "S", 0.3)]
    elif trade == "tanner":
        ops = [lz.group("fleshing", tuple(outer) + inner, 0.4), lz.group("vats", inner + tuple(outer), 0.5),
               lz.hang("Stretched Hide", walls[-1], 0.5),
               lz.scatter(("Barrel", "Water Butt", "Tool Rack", "Crate"), _n(rect, 9.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "cooper":
        ops = [lz.group("cooper", tuple(outer) + inner, 0.4), lz.free("Brazier", 0.55, 0.55),
               lz.group("staves", inner + tuple(outer), 0.5), lz.wall("Workbench", walls[-1], 0.5),
               lz.scatter(("Barrel", "Barrel", "Crate", "Grindstone"), _n(rect, 9.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "carpenter":
        ops = [lz.group("joinery", tuple(outer) + inner, 0.4)]
        if big or tier == "rich":
            ops.append(lz.group("joinery", inner + tuple(outer), 0.5))
        ops += [lz.wall("Grindstone", walls[-1], 0.6), lz.group("staves", walls, 0.8),
                lz.scatter(("Crate Stack", "Crate", "Broom", "Stool"), _n(rect, 9.0, 1, 3), walls),
                lz.light("Lantern", "S", 0.3)]
    elif trade == "apothecary":
        ops = [lz.group("still", tuple(outer) + inner, ft), lz.group("physic", inner + tuple(outer), 0.5),
               lz.group("simples", walls, 0.7), lz.rafter("Hanging Herbs", 0.5, 0.5),
               lz.scatter(("Cauldron", "Basket", "Shelf", "Chest"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "barber":
        h_sides = ("N",) + tuple(s for s in outer if s != "N") if (rect[2] - rect[0]) < 3.0 else outer
        ops = [lz.hearth(h_sides, ft, vignette="hearth_pot", now=1),
               lz.group("surgery", inner + tuple(outer), 0.5, slide_step=0.1),
               lz.group("simples", walls, 0.7),
               lz.scatter(("Basket", "Chest", "Stool", "Shelf"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "scribe":
        ops = [lz.group("scribery", tuple(outer) + inner, 0.4),
               lz.group("rolls", inner + tuple(outer), 0.6),
               lz.wall("Lectern", walls[-1], 0.5),
               lz.scatter(("Chest", "Shelf", "Stool", "Candle Stand"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "fletcher":
        ops = [lz.group("fletching_shop", tuple(outer) + inner, 0.4),
               lz.group("staves", inner + tuple(outer), 0.6),
               lz.scatter(("Basket", "Crate", "Stool", "Shelf"), _n(rect, 9.0, 1, 3), walls),
               _light(tier, "S", 0.3)]
    elif trade == "glass":
        ops = [lz.hearth(outer, ft, vignette="glassworks", now=3),
               lz.wall("Workbench", inner[0] if inner else "N", 0.5),
               lz.group("staves", walls, 0.7),
               lz.scatter(("Barrel", "Crate", "Water Butt", "Sack Pile"), _n(rect, 9.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "potter":
        ops = [lz.hearth(outer, ft, vignette="kiln", now=3),
               lz.wall("Workbench", inner[0] if inner else "N", 0.5),
               lz.group("staves", walls, 0.7),
               lz.scatter(("Barrel", "Basket", "Water Butt", "Sack Pile"), _n(rect, 9.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    elif trade == "brewer":
        ops = [lz.hearth(outer, ft, vignette="brewhouse", now=3),
               lz.group("casks", inner + tuple(outer), 0.5),
               lz.group("flour", walls, 0.7),
               lz.scatter(("Beer Barrel", "Barrel", "Water Butt", "Sack Pile"), _n(rect, 9.0, 1, 3), walls),
               lz.light("Lantern", "S", 0.3)]
    else:  # jeweler
        ops = [lz.group("goldsmith", tuple(outer) + inner, 0.4), lz.group("strongbox", inner + tuple(outer), 0.5),
               lz.scatter(("Shelf", "Stool", "Chest", "Candle Stand"), _n(rect, 9.0, 1, 2), walls),
               _light(tier, "S", 0.3)]
    return ops


def _store_ops(trade, rect, v):
    gid = {"smith": "iron", "baker": "flour", "tailor": "bolts_wide", "draper": "bolts_wide", "mercer": "bolts",
           "weaver": "wool", "tanner": "hides", "cooper": "staves", "carpenter": "timber", "apothecary": "store",
           "jeweler": "strongbox", "barber": "store", "scribe": "rolls", "fletcher": "staves",
           "glass": "staves", "potter": "store", "brewer": "casks"}[trade]
    pool = {"smith": ("Iron Rack", "Charcoal Bin", "Crate", "Sack Pile"), "baker": ("Sack Pile", "Sack Pile", "Barrel", "Basket"),
            "weaver": ("Sack Pile", "Basket", "Sack Pile", "Crate"), "tanner": ("Barrel", "Chest", "Crate", "Sack Pile"),
            "cooper": ("Barrel", "Barrel", "Crate Stack", "Crate"), "carpenter": ("Crate Stack", "Crate", "Tool Rack", "Barrel"),
            "jeweler": ("Chest", "Chest", "Shelf", "Crate"), "barber": ("Apothecary Cabinet", "Shelf", "Basket", "Chest"),
            "scribe": ("Shelf", "Chest", "Crate", "Basket"), "fletcher": ("Crate Stack", "Barrel", "Basket", "Shelf"),
            "glass": ("Sack Pile", "Barrel", "Crate Stack", "Crate"), "potter": ("Sack Pile", "Barrel", "Crate", "Basket"),
            "brewer": ("Beer Barrel", "Barrel", "Sack Pile", "Crate")}.get(trade, ("Shelf", "Chest", "Crate Stack", "Crate"))
    return [lz.windows_max(1), lz.group(gid, ("N", "E", "W"), 0.5), lz.scatter(pool, _n(rect, 6.0, 2, 4)),
            _small_light(rect, v["wealth"])]


def _small_light(rect, tier, side="S", t=0.5):
    """A back room's light (a store, a loft, the garret): a poor house's rushlight, else a lantern hung on the wall (a
    candle stand found no floor clear of a small loft's doors and its sacks, and the loft was left dark). Never a
    rushlight in a house that is not poor (the room-lighting law, fittings_probe F8)."""
    if tier == "poor":
        return lz.light("Rushlight Holder", side, t)
    return lz.light("Lantern", side, t)


def _loft_ops(rect, v):
    """A store loft: the hall's store room (town_hall_plan._store_ops), lit as the house's back rooms are."""
    # (one window: a small loft's two doors and two windows left no wall for its light, look bench round 2)
    return [lz.windows_max(1)] + [op if op["op"] != "light" else _small_light(rect, v["wealth"])
                                  for op in th._store_ops(rect)]


def _coal_ops(rect, v):
    return [lz.group("iron", ("N", "W", "E"), 0.5),
            lz.scatter(("Charcoal Bin", "Charcoal Bin", "Sack Pile", "Crate"), _n(rect, 6.0, 2, 5)),
            _small_light(rect, v["wealth"])]


def _tanyard_ops(rect, v):
    # (one window: the drying frames and the hides want the long walls)
    return [lz.windows_max(1, prefer=("N", "S")), lz.group("vats", ("W", "N", "E"), 0.4),
            lz.group("vats", ("N", "E", "W"), 0.6), lz.group("drying", ("E", "W", "N"), 0.5),
            lz.hang("Stretched Hide", "W", 0.7),
            lz.scatter(("Barrel", "Water Butt", "Barrel"), _n(rect, 10.0, 1, 3)), lz.light("Lantern", "S", 0.5)]


def _timberyard_ops(rect):
    return [lz.group("timber", ("W", "N", "E"), 0.4), lz.group("timber", ("N", "E", "W"), 0.7),
            lz.scatter(("Crate Stack", "Crate", "Tool Rack"), _n(rect, 9.0, 1, 3)), lz.light("Lantern", "S", 0.5)]


def _looms_ops(rect, v):
    return [lz.windows_max(1, prefer=("N", "S", "E")), lz.group("loom", ("W", "N", "E"), 0.3),
            lz.group("loom", ("N", "E", "W"), 0.7), lz.group("spinning", ("E", "W", "N"), 0.5),
            _light(v["wealth"], "S", 0.5)]


def _office_ops(rect, v):
    return [lz.table(("S", "E", "W", "N"), "counting"), lz.group("rolls", ("N", "E", "W"), 0.5),
            lz.hang("Tally Board", "W", 0.5), _light(v["wealth"], "N", 0.85),
            lz.scatter(("Chest", "Shelf", "Stool"), _n(rect, 12.0, 1, 2))]


def _solar_ops(trade, rect, v, cooks, hall=False):
    """The solar over the shop (the townhouse's HALL: its board under the street window, a hanging on its wall but in a
    poor house). Its fire on a side wall, else on the street wall (a mid-row house's side walls are its neighbours')."""
    tier = v["wealth"]
    ops = [lz.hearth(("W", "E", "N", "S"), 0.5, vignette="hearth_pot" if cooks else "hearth_seat"),
           lz.table(("S", "W", "E", "N"), "table_window")]
    if trade in ("weaver", "tailor"):
        ops.append(lz.wall("Spinning Wheel", "N", 0.7))
    if tier == "rich" or (hall and tier != "poor"):
        ops.append(lz.hang("Tapestry", "N", 0.4))
    ops += [lz.scatter(("Cupboard", "Chest", "Shelf", "Basket", "Chest"), _n(rect, 10.0, 1, 3), ("N", "E", "W")),
            _light(tier, "N", 0.2)]
    return ops


def _chamber_ops(rect, v, beds):
    tier = v["wealth"]
    return [lz.sleep("Bed", beds, chest="foot"), lz.wall("Washbasin", "S", 0.8),
            lz.scatter(("Chest", "Shelf", "Stool", "Cupboard"), _n(rect, 9.0, 1, 3)), _light(tier, "S", 0.25)]


def _garret_ops(rect, v, beds):
    return [lz.sleep("Bed", beds, chest=None),
            lz.scatter(("Chest", "Stool", "Basket"), _n(rect, 8.0, 1, 2)), _small_light(rect, v["wealth"])]


def _drying_ops(rect, v):
    # (one window: the drying frames want the walls)
    return [lz.windows_max(1, prefer=("N", "S")), lz.group("drying", ("N", "W", "E"), 0.4),
            lz.group("drying", ("W", "E", "N"), 0.7), lz.hang("Stretched Hide", "E", 0.5),
            lz.rafter("Hung Pelts", 0.4, 0.5), lz.rafter("Hung Pelts", 0.65, 0.5), _small_light(rect, v["wealth"])]


def _woolloft_ops(rect, v):
    return [lz.group("wool", ("N", "W", "E"), 0.5), lz.scatter(("Basket", "Sack Pile", "Crate", "Sack"), _n(rect, 7.0, 1, 4)),
            _small_light(rect, v["wealth"])]


def _stair_ops(rect, v):
    """The stair's light, hung on its wall: a poor house's rushlight, else a lantern (a stair room has no floor to
    spare for a stand, and the engine's own fallback is a rushlight)."""
    return [lz.light("Rushlight Holder" if v["wealth"] == "poor" else "Lantern", "S", 0.5)]


# ---------------------------------------------------------------------------
# THE FORMS (P8, 2026-11-14). The user (11-14, after the look branch's shops): "alright but they all have the same
# layout. I would like to see more procedural generation, so the buildings don't look the same every time you visit
# the same type in a different city!" -- and the standing rule on generators: grown and asymmetric is the norm, the
# regular a rare seeded case; the variety keyed on the BUILDING, large enough for a visitor to notice (an arrangement,
# not a jitter).
#
# So a shop is first given one of five FORMS, a seeded choice among those its real lot fits (its w x l, a corner or a
# mid-row plot, a yard behind it: lot_context, from the v2 town plan), then within the form its own arrangement (where
# the stair is, an open arch or a separate back room, a kitchen below or the solar cooking above, the trade's set
# pieces, the counter's wall, the shop's depth), then its furnishing by the house's means (the town's wealth tier,
# drifted by the lot's size against the trade's usual one: a big lot is a richer house).
#
#   burgage     the deep narrow burgage house: the shop across the front, a SIDE PASSAGE along one wall from the shop
#               to the back, the work room and the back rooms off it, the stair at the passage's end or in a back room
#   side_entry  the corner or side-entry house: the street door off-centre in a shop that takes one hand of the front,
#               the trade's WORK ROOM beside it on the street (on a corner plot, on the open side)
#   stall       the poor one-storey stall-house: the shop and the work room behind it under one roof, a LADDER in a back
#               corner to a sleeping loft over the back half (the front open to the rafters)
#   yard        the wide yard-backed workshop (the smith, the tanner, the cooper, the carpenter): a shallow shop open by
#               an ARCH into a great work room, the stair at its side, the trade's YARD across the back (no storey over it)
#   townhouse   the two-storey merchant townhouse: the shop (a counting room beside it on a wide lot), the stair straight
#               behind it, the household's KITCHEN behind the shop, the work room behind that, a HALL upstairs
#
# THE STREET DOOR IS THE TOWN'S (town_plan._brec, the one-frame law town_plan_probe checks): local (0, -l/2), the front
# face's middle. A form never moves it; it moves the rooms round it (the side-entry shop's door stands off its own
# middle, the townhouse's stair is seen through it).
# ---------------------------------------------------------------------------
FORMS = ("burgage", "side_entry", "stall", "yard", "townhouse")
YARD_TRADES = ("smith", "tanner", "cooper", "carpenter", "brewer")
MERCHANT_TRADES = ("mercer", "draper", "jeweler", "apothecary", "tailor", "weaver",
                   "barber", "scribe", "glass", "brewer")
PASSAGE_W = 2.0                  # the burgage house's side passage
LADDER = (2.0, 2.6)              # the stall-house's loft ladder (its room's width, its length)
CELL_LEAST = 2.0                 # no room narrower (validate_plan's floor is 1.9)
# the trade's usual lot (m2): a lot well over it is a richer house, well under it a poorer one (house_means)
TRADE_AREA = {"smith": 160.0, "baker": 100.0, "tailor": 80.0, "draper": 100.0, "mercer": 100.0, "weaver": 110.0,
              "tanner": 300.0, "cooper": 100.0, "carpenter": 180.0, "apothecary": 85.0, "jeweler": 60.0,
              "barber": 80.0, "scribe": 80.0, "fletcher": 90.0, "glass": 130.0, "potter": 110.0, "brewer": 300.0}
_YARD_NAME = {"tanner": "Tan Yard", "carpenter": "Timber Yard", "cooper": "Stave Yard", "smith": "Smithy Yard",
              "brewer": "Brewyard"}


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def stair_w(w):
    return _clamp(0.28 * w, 2.2, 3.0)


def lot_context(slot, layout=None):
    """What the town plan knows of a shop's lot, pure: {"touch_left", "touch_right" (a row neighbour against that side
    wall, seen from the street facing the door: left is the lot's +x), "yard" (metres of its plot behind its back
    wall)}. `slot` a v2 layout building, `layout` its layout (for the plot); a slot with none of it gives False / 0."""
    rt = slot.get("row_touch") or {}
    out = {"touch_left": bool(rt.get("left")), "touch_right": bool(rt.get("right")), "yard": 0.0}
    plots = (layout or {}).get("plots") or []
    pi = slot.get("plot")
    try:
        if isinstance(pi, int) and 0 <= pi < len(plots) and plots[pi].get("poly"):
            a = math.radians(float(slot.get("angle", 0.0)))
            c, s = math.cos(a), math.sin(a)
            ys = [-(float(px) - float(slot["x"])) * s + (float(pz) - float(slot["z"])) * c
                  for px, pz in plots[pi]["poly"]]
            out["yard"] = round(max(0.0, max(ys) - float(slot["l"]) / 2.0), 2)
    except (KeyError, TypeError, ValueError):
        pass
    return out


def house_means(trade, tier, w, l, key):
    """The house's means: the town's wealth tier, a step up for a lot well over the trade's usual (a seeded half of
    them) and a step down for one well under it. Pure, stable per `key`."""
    tiers = th.WEALTH_TIERS
    i = tiers.index(tier if tier in tiers else "middling")
    ratio = (w * l) / TRADE_AREA.get(trade, 100.0)
    u = _u(key, "means")
    if ratio >= 1.25 and u < 0.5:
        i += 1
    elif ratio <= 0.8 and u < 0.5:
        i -= 1
    return tiers[max(0, min(len(tiers) - 1, i))]


def forms_for(trade, w, l, tier="middling"):
    """The forms a w x l lot fits for `trade` (never empty for a lot of MIN_LOT or more: the stall-house fits any)."""
    area = w * l
    fits = []
    if 5.6 <= w <= 9.8 and l >= 10.5 and l >= 1.3 * w:
        fits.append("burgage")
    if w >= 9.0 and l >= 9.0:
        fits.append("side_entry")
    if (l <= 13.5 and area <= 105.0) or (tier == "poor" and l <= 16.0):
        fits.append("stall")
    if trade in YARD_TRADES and w >= 8.0 and l >= 12.0:
        fits.append("yard")
    if tier != "poor" and w >= 6.8 and l >= 11.0 and (trade in MERCHANT_TRADES or tier == "rich"):
        fits.append("townhouse")
    if not fits:
        fits.append("stall")
    return fits


def _form_weight(form, trade, w, l, tier, lot):
    corner = bool(lot) and (bool(lot.get("touch_left")) != bool(lot.get("touch_right")))
    if form == "burgage":
        return 3.0
    if form == "side_entry":
        return 2.0 + (2.0 if corner else 0.0)
    if form == "stall":
        return (3.0 if tier == "poor" else 1.0) + (1.0 if w * l < 70.0 else 0.0)
    if form == "yard":
        return 3.0 + (2.0 if lot and lot.get("yard", 0.0) >= 4.0 else 0.0)
    return 2.0 + (2.0 if tier == "rich" else 0.0)


def choose_form(trade, w, l, key, tier="middling", lot=None, fits=None):
    """The seeded form among those the lot fits (weighted: the poor take the stall-house, a corner the side entry, a
    yard-backed plot the yard workshop more often)."""
    fits = list(fits or forms_for(trade, w, l, tier))
    ws = [_form_weight(f, trade, w, l, tier, lot) for f in fits]
    t = _u(key, "form") * sum(ws)
    for f, wt in zip(fits, ws):
        if t < wt:
            return f
        t -= wt
    return fits[-1]


def form_variety(trade, key, form):
    """The arrangement within the form (pure, stable per `key`)."""
    return {"stair": th._pick({"burgage": ("back", "room"), "side_entry": ("workside", "shopside")}.get(
                form, ("side",)), key, "stair"),
            "arch": _u(key, "arch") < 0.5,
            "split": th._pick((0.1, 0.18, 0.26), key, "split"),
            "back": th._pick(("kitchen", "store", "office"), key, "back"),
            "set": int(_u(key, "set") * 2) % 2}


def _col(cx1, cx2, ya, yz, most=6.0, least=2.4):
    ys = th._split(ya, yz, most, least)
    return [(cx1, ys[i], cx2, ys[i + 1]) for i in range(len(ys) - 1)]


def _stair_col(cx1, cx2, ya, yz, side, sw, slen):
    """A column (cx1..cx2, ya..yz) with the stair at its front on its `side` wall: (stair, beside | None, behind | None)."""
    width = cx2 - cx1
    s_len = min(slen, yz - ya)
    if (yz - ya) - s_len < CELL_LEAST:
        s_len = yz - ya
    if width - sw < CELL_LEAST:
        sw = width - CELL_LEAST if width - CELL_LEAST >= 2.2 else width
    if sw >= width - 1e-6:
        stair, beside = (cx1, ya, cx2, ya + s_len), None
    elif side == "E":
        stair, beside = (cx2 - sw, ya, cx2, ya + s_len), (cx1, ya, cx2 - sw, ya + s_len)
    else:
        stair, beside = (cx1, ya, cx1 + sw, ya + s_len), (cx1 + sw, ya, cx2, ya + s_len)
    behind = (cx1, ya + s_len, cx2, yz) if yz - (ya + s_len) > 1e-6 else None
    return stair, beside, behind


def _g_burgage(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(v["front_f"] * l, 3.4, 5.2)
    st = v["stair"]
    if st == "room" and l - df < STAIR_LEN + 3.4:
        st = "back"
    if l - df < STAIR_LEN + 2.4:
        df = max(3.4, l - STAIR_LEN - 2.4)
    if l - df < STAIR_LEN + 2.4:
        return None
    yb = y0 + df
    xp = x1 - PASSAGE_W
    sw = stair_w(w)
    cells = [("shop", "shop", (x0, y0, x1, yb))]
    if st == "back":
        stair = (xp, y1 - STAIR_LEN, x1, y1)
        cells.append(("passage", "passage", (xp, yb, x1, y1 - STAIR_LEN)))
        wend = y1
    else:
        cells.append(("passage", "passage", (xp, yb, x1, y1)))
        ys = y1 - STAIR_LEN
        if (xp - x0) - sw >= CELL_LEAST:
            stair = (xp - sw, ys, xp, y1)
            cells.append(("store_sb", "store", (x0, ys, xp - sw, y1)))
        else:
            stair = (x0, ys, xp, y1)
        wend = ys
    rest = wend - yb
    yw = yb + _clamp(0.55 * rest, 3.4, 6.5)
    if wend - yw < 2.4:
        yw = wend
    cells.append(("work", "work", (x0, yb, xp, yw)))
    for j, rect in enumerate(_col(x0, xp, yw, wend) if wend - yw > 1e-6 else []):
        cells.append((f"fill_r{j}", None, rect))
    opens = {"passage"} | ({"work"} if v["arch"] else set())
    return {"cells": cells, "stair": stair, "opens": opens, "grand": {"work"} if v["arch"] else set(),
            "front_side": True,  # (the passage side: the counter and the wares keep off it)
            "up": {"y_lo": y0, "yf": yb, "top": y1}, "stair_kind": st}


def _g_side(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(0.42 * l, 4.0, 6.5)
    if l - df < 3.4:
        df = l - 3.4
    yb = y0 + df
    xs = _clamp(v["split"] * w, DOOR_MARGIN, w / 2.0 - 3.2)
    if w / 2.0 - xs < 3.2 - 1e-6:
        return None
    cells = [("shop", "shop", (x0, y0, xs, yb)), ("work", "work", (xs, y0, x1, yb))]
    sw = stair_w(w)
    opens = {"work"}
    if v["stair"] == "workside":
        stair, beside, behind = _stair_col(xs, x1, yb, y1, "E", sw, STAIR_LEN)
        if beside:
            cells.append(("store_sb", "store", beside))
        for j, rect in enumerate(_col(xs, x1, behind[1], y1) if behind else []):
            cells.append((f"store_w{j}", None, rect))
        for j, rect in enumerate(_col(x0, xs, yb, y1)):
            cells.append(("back" if j == 0 else f"fill_r{j}", v["back"] if j == 0 else None, rect))
        opens.add("back")
    else:
        stair, beside, behind = _stair_col(x0, xs, yb, y1, "W", sw, STAIR_LEN)
        if beside:
            cells.append(("back", v["back"], beside))
            opens.add("back")
        for j, rect in enumerate(_col(x0, xs, behind[1], y1) if behind else []):
            cells.append((f"fill_r{j}", None, rect))
            if not beside and j == 0:
                opens.add(f"fill_r{j}")
        for j, rect in enumerate(_col(xs, x1, yb, y1)):
            cells.append((f"store_w{j}", None, rect))
    return {"cells": cells, "stair": stair, "opens": opens, "grand": set(), "front_side": True,
            "up": {"y_lo": y0, "yf": yb, "top": y1}, "stair_kind": v["stair"]}


def _g_stall(w, l, v, trade=None):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(0.48 * l, 3.75, 5.0)
    lw, ll = LADDER
    if trade == "barber" and l < 8.0:
        df = min(df, 3.4)
        lw = max(lw, 2.2)
    if l - df < 3.0:
        df = l - 3.0
    yb = y0 + df
    cells = [("shop", "shop", (x0, y0, x1, yb))]
    if (y1 - yb) - ll >= CELL_LEAST:
        stair = (x1 - lw, y1 - ll, x1, y1)
        cells.append(("store_sb", "store", (x1 - lw, yb, x1, y1 - ll)))
    else:
        stair = (x1 - lw, yb, x1, y1)
    yw = y1 if (y1 - yb) <= 7.5 else yb + _clamp(0.5 * (y1 - yb), 3.4, 6.0)
    cells.append(("work", "work", (x0, yb, x1 - lw, yw)))
    for j, rect in enumerate(_col(x0, x1 - lw, yw, y1) if y1 - yw > 1e-6 else []):
        cells.append((f"fill_r{j}", None, rect))
    return {"cells": cells, "stair": stair, "opens": {"work"}, "grand": {"work"} if v["arch"] else set(),
            "front_side": False, "up": {"y_lo": yb, "yf": None, "top": y1}, "stair_kind": "ladder"}


def _g_yard(w, l, v, trade):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(0.3 * l, 3.4, 4.6)
    yb = y0 + df
    behind = y1 - yb
    yard_d = _clamp(0.34 * behind, 3.4, 7.0) if behind - 3.4 >= 4.4 else 0.0
    yw = y1 - yard_d
    sw = stair_w(w)
    cells = [("shop", "shop", (x0, y0, x1, yb))]
    if w - sw > MAIN_MOST:
        # a wide lot: a work room against each side wall, the stair's column between them (so no work room is an
        # inner one with no outer wall for its fire)
        half = (w - sw) / 2.0
        sx = x0 + half
        stair, _beside, after = _stair_col(sx, sx + sw, yb, yw, "E", sw, STAIR_LEN)
        cells += [("work", "work", (x0, yb, sx, yw)), ("work2", "work2", (sx + sw, yb, x1, yw))]
        opens = {"work", "work2"}
    else:
        stair, _beside, after = _stair_col(x1 - sw, x1, yb, yw, "E", sw, STAIR_LEN)
        cells.append(("work", "work", (x0, yb, x1 - sw, yw)))
        opens = {"work"}
    if after:
        cells.append(("store_sb", "store", after))
    if yard_d > 0.0:
        cells.append(("yard", "yard", (x0, yw, x1, y1)))
    return {"cells": cells, "stair": stair, "opens": opens, "grand": set(opens), "front_side": False,
            "up": {"y_lo": y0, "yf": yb, "top": yw}, "stair_kind": "side"}


def _g_townhouse(w, l, v):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    df = _clamp(v["front_f"] * l, 3.8, 5.4)
    df = min(df, l - 7.4)
    if df < 3.4 - 1e-6:
        return None
    yb = y0 + df
    cells = []
    opens = set()
    side = False
    if w >= 9.4:
        xs = _clamp(v["split"] * w, DOOR_MARGIN, w / 2.0 - 2.6)
        cells += [("shop", "shop", (x0, y0, xs, yb)), ("office", "office", (xs, y0, x1, yb))]
        opens.add("office")
        side = True
    else:
        cells.append(("shop", "shop", (x0, y0, x1, yb)))
    sw = stair_w(w)
    stair, _bs, after = _stair_col(x1 - sw, x1, yb, y1, "E", sw, STAIR_LEN)
    for j, rect in enumerate(_col(x1 - sw, x1, after[1], y1) if after else []):
        cells.append((f"store_e{j}", None, rect))
    xm = x1 - sw
    rest = y1 - yb
    yk = yb + _clamp(0.45 * rest, 4.0, 5.5)
    if y1 - yk < 3.4:
        yk = y1 - 3.4
    cells.append(("kitchen_k", "kitchen", (x0, yb, xm, yk)))
    opens.add("kitchen_k")
    yw = yk + _clamp(0.6 * (y1 - yk), 3.4, 6.5)
    if y1 - yw < 2.4:
        yw = y1
    cells.append(("work", "work", (x0, yk, xm, yw)))
    for j, rect in enumerate(_col(x0, xm, yw, y1) if y1 - yw > 1e-6 else []):
        cells.append((f"fill_r{j}", None, rect))
    return {"cells": cells, "stair": stair, "opens": opens, "grand": set(), "front_side": side,
            "up": {"y_lo": y0, "yf": yb, "top": y1}, "stair_kind": "front"}


def _geometry_form(form, trade, w, l, v):
    if form == "burgage":
        return _g_burgage(w, l, v)
    if form == "side_entry":
        return _g_side(w, l, v)
    if form == "yard":
        return _g_yard(w, l, v, trade)
    if form == "townhouse":
        return _g_townhouse(w, l, v)
    return _g_stall(w, l, v, trade)


def _upper(w, stair, up):
    """The upper storey's cells round the stair (whose rect is the ground stair's): [(where, rect)], where front (the
    band over the shop), landing (before the stair: the way to the rooms), back (behind it) or side (the strips beside
    the stair's column, cut along their length). None when the stair leaves a sliver no room can be."""
    x0, x1 = -w / 2.0, w / 2.0
    y_lo, yf, top = up["y_lo"], up["yf"], up["top"]
    sx1, sy1, sx2, sy2 = stair
    cells = []
    yz0 = y_lo
    if yf is not None:
        yf = min(yf, sy1)
        if sy1 - yf < CELL_LEAST:
            yf = sy1
        if yf - y_lo < CELL_LEAST:
            return None
        cells.append(("front", (x0, y_lo, x1, yf)))
        yz0 = yf
    if sy1 - yz0 >= CELL_LEAST:
        cells.append(("landing", (sx1, yz0, sx2, sy1)))
    elif sy1 - yz0 > 1e-6:
        return None
    if top - sy2 >= CELL_LEAST:
        cells.append(("back", (sx1, sy2, sx2, top)))
    elif top - sy2 > 1e-6:
        return None
    for a, b in ((x0, sx1), (sx2, x1)):
        if b - a >= CELL_LEAST:
            cells += [("side", r) for r in _col(a, b, yz0, top, 4.8, 2.4)]
        elif b - a > 1e-6:
            return None
    return cells


# what each room is: (style kind, room_role, private: never a passage)
_ROOM = {
    "shop": ("workshop", None, False), "work": ("workshop", None, False), "work2": ("workshop", None, False),
    "store": ("storage", None, False), "coal": ("storage", None, False), "kitchen": ("kitchen", "kitchen", False),
    "tanyard": ("workshop", None, False), "timberyard": ("storage", None, False), "looms": ("workshop", None, False),
    "office": ("workshop", None, False), "stairs": ("stair", None, False), "passage": ("passage", None, False),
    "yard": ("workshop", None, False), "landing": ("passage", None, False),
    "solar": ("hall", None, False), "hall_up": ("hall", None, False), "chamber": ("bedroom", None, True),
    "garret": ("bedroom", None, True), "loftbed": ("bedroom", None, True),
    "storeloft": ("storage", None, False), "drying": ("storage", None, False), "woolloft": ("storage", None, False),
}
_FLOOR = {"shop": "planks", "work": "stone", "work2": "stone", "store": "dirt", "coal": "dirt", "kitchen": "stone",
          "tanyard": "dirt", "timberyard": "dirt", "looms": "planks", "office": "planks", "stairs": "stone",
          "passage": "stone", "yard": "dirt"}
_WORK_FLOOR = {"smith": "dirt", "baker": "stone", "tanner": "dirt", "cooper": "dirt", "carpenter": "dirt",
               "glass": "stone", "potter": "dirt", "brewer": "stone"}


def _name(trade, what, extra_store=False):
    work, store, office, _fill = TRADES[trade]
    return {"shop": "Shop", "work": work, "work2": work, "store": "Store Room" if extra_store else store,
            "coal": "Coal Store", "kitchen": "Kitchen", "tanyard": "Tan Yard", "timberyard": "Timber Yard",
            "looms": "Loom Room", "office": office, "stairs": "Stairs", "solar": "Solar", "chamber": "Chamber",
            "garret": "Garret", "storeloft": "Store Loft", "drying": "Drying Loft", "woolloft": "Wool Loft",
            "passage": "Passage", "landing": "Landing", "yard": _YARD_NAME.get(trade, "Yard"), "hall_up": "Hall",
            "loftbed": "Sleeping Loft"}[what]


def _lot_sides(rect, w, l):
    x1, y1, x2, y2 = rect
    out = []
    if abs(y1 + l / 2.0) < 1e-6:
        out.append("S")
    if abs(y2 - l / 2.0) < 1e-6:
        out.append("N")
    if abs(x1 + w / 2.0) < 1e-6:
        out.append("W")
    if abs(x2 - w / 2.0) < 1e-6:
        out.append("E")
    return out


def _outer(rect, w, l, party):
    """A room's outer walls (unmirrored), the back first, then the sides, the street last: what its fire and its
    benches prefer. A party wall (a row neighbour's) is no outer wall, unless it is the room's only one."""
    sides = _lot_sides(rect, w, l)
    order = [s for s in ("N", "W", "E", "S") if s in sides]
    open_ = [s for s in order if s not in party]
    return tuple(open_ or order)


def plan_town_shop(subcategory, key, w, l, headcount=None, mirror_key=None, town_key=None, wealth=None, lot=None,
                   form=None, cradles=0):
    """The plan of a town shop of `subcategory` (SHOP_KINDS) on a w x l lot (landmark_plans' plan shape, `zones` on
    every room, `what` naming each room's part), or None when the kind has no plan here or the lot is too small (the
    caller keeps the old kit). Deterministic: every pick is keyed on the town and the lot (`town_key`, `mirror_key`:
    town_hall_plan.lot_key), never on the structure's id. `headcount` the household (None: OCCUPATIONS'); `wealth` the
    furnishing's tier (None: middling); `lot` lot_context's {touch_left, touch_right, yard} (None: a free-standing lot
    with no yard known); `form` forces a form of FORMS (the probe's and the bench's; None: choose_form; a form the lot
    does not fit gives None)."""
    trade = SHOP_KINDS.get(subcategory)
    if trade is None:
        return None
    w, l = float(w), float(l)
    if w < MIN_LOT[0] - 1e-6 or l < MIN_LOT[1] - 1e-6:
        return None
    hc = headcount_of(subcategory) if headcount is None else max(1, int(headcount))
    mkey = str(mirror_key or key)
    vkey = f"{town_key}|{mkey}" if town_key else mkey
    tier = wealth if wealth in th.WEALTH_TIERS else "middling"
    lot = dict(lot or {})
    fits = forms_for(trade, w, l, tier)
    if form is not None and form not in fits:
        return None
    var0 = shop_variety(trade, vkey, tier)
    order = [form] if form else [choose_form(trade, w, l, vkey, tier, lot, fits)]
    if not form:
        order += [f for f in fits if f not in order]
    best = None
    for f in order:
        plan = _plan_form(subcategory, trade, key, w, l, hc, mkey, vkey, tier, lot, f, var0, cradles=cradles)
        if plan is None:
            continue
        if not plan["missed"]:
            return plan
        if form:
            return None             # (a forced form the fit cannot furnish cleanly: the lot does not take it)
        # (a form whose rooms the fitter could not furnish -- a forge with no wall for it on a narrow burgage plot --
        # gives way to the next the lot fits; the least-missed is kept when none is clean)
        if best is None or len(plan["missed"]) < len(best["missed"]):
            best = plan
    return best


def _plan_form(subcategory, trade, key, w, l, hc, mkey, vkey, tier, lot, form, var0, cradles=0):
    """plan_town_shop for one form (None when the lot leaves a sliver it cannot be)."""
    fv = form_variety(trade, vkey, form)
    g = _geometry_form(form, trade, w, l, dict(var0, **fv))
    if g is None:
        return None
    ups = _upper(w, g["stair"], g["up"])
    if ups is None:
        return None
    var = dict(var0, **fv, form=form)
    var["stair_at"] = g["stair_kind"]

    # THE HAND, and the row's party walls. Left (seen from the street) is the lot's +x. The form's feature side is its
    # E (unmirrored): the side-entry work room, the townhouse's counting room and the yard's stair go to the open side
    # of a corner plot; the burgage passage keeps to the party wall (its rooms take the open side's light); a
    # free-standing or mid-row lot's hand is seeded on the lot.
    touch_e, touch_w = bool(lot.get("touch_left")), bool(lot.get("touch_right"))
    if touch_e != touch_w:
        free_actual = "W" if touch_e else "E"
        feature_actual = free_actual if form in ("side_entry", "townhouse", "yard") else touch_e and "E" or "W"
        mirrored = feature_actual == "W"
    else:
        mirrored = _u(mkey, "mirror") < 0.5
    party_actual = ({"E"} if touch_e else set()) | ({"W"} if touch_w else set())
    party_raw = {({"E": "W", "W": "E"}[s] if mirrored else s) for s in party_actual}

    p = lp._P(subcategory, str(key), hc)
    kit = "stone_timber" if tier == "rich" else "timber_frame"
    kinds = {}
    stores_named = []

    def add(rkey, what, rect, z):
        skind, role, _private = _ROOM[what]
        if z > 0:
            floor = "planks"
        elif what in ("work", "work2"):
            floor = _WORK_FLOOR.get(trade, "planks")
        else:
            floor = _FLOOR.get(what, "planks")
        extra = False
        if what == "store":
            extra = bool(stores_named)
            stores_named.append(rkey)
        # the stair's own kind rides its rooms' blobs (landmark_plans' emitter writes it): the stall-house's loft is
        # reached by a LADDER, every other form's by a straight flight -- what the client draws in the stair room
        # (g["stair_kind"] is the form's stair PLACE, not its kind, and is never sent)
        sk = (("ladder" if form == "stall" else "straight") if what == "stairs" else None)
        p.room(rkey, _name(trade, what, extra), rect, z=z, kind=skind, floor=floor,
               wall="timber", windows=(skind not in ("stair", "passage") and what != "yard"), kit=kit,
               stair_kind=sk)
        r = p.rooms[-1]
        r["role"] = role
        r["reserved"] = False
        # the light the engine stands where the program's own found no place (landmark_plans._light_name): a lantern
        # hung on the wall -- never a rushlight in a house that is not poor
        r["light_name"] = "Lantern"
        kinds[rkey] = what

    # ---- the ground floor ------------------------------------------------------------------------
    # the back rooms the form leaves open take, in the shop's own order, the trade's fill (its kitchen, its coal, its
    # looms, its yard...), then a counting room in a house that is not poor, then stores
    fixed = {wh for _k, wh, _r in g["cells"] if wh in ("kitchen", "office")}
    fill = [f for f in list(var["fill"]) + (["office"] if var["wealth"] != "poor" else []) if f not in fixed]
    for rkey, what, rect in g["cells"]:
        if what is None:
            what = fill.pop(0) if fill else "store"
            while what in ("kitchen", "office") and what in kinds.values() and fill:
                what = fill.pop(0)
            if what in ("kitchen", "office") and what in kinds.values():
                what = "store"
            if what in ("tanyard", "timberyard", "looms") and min(rect[2] - rect[0], rect[3] - rect[1]) < 3.0:
                what = "store"
        add(rkey, what, rect, 0)
    add("stairs0", "stairs", g["stair"], 0)

    # ---- the upper floor -------------------------------------------------------------------------
    want_garret = hc >= 2
    loft_what = {"tanner": "drying", "weaver": "woolloft"}.get(trade, "storeloft")
    sx1, _sy1, sx2, _sy2 = g["stair"]
    sides = [r for wh, r in ups if wh == "side"]

    def near_stair(r):
        return 0 if (abs(r[2] - sx1) < 1e-6 or abs(r[0] - sx2) < 1e-6) else 1
    sides_ord = sorted(sides, key=lambda r: (near_stair(r), -_area(r), r[1], r[0]))
    roles = {}
    for i, r in enumerate(sides_ord):
        if form == "stall":
            roles[r] = "loftbed" if i == 0 else loft_what
        elif i == 0:
            roles[r] = "chamber"
        elif i == 1 and want_garret:
            roles[r] = "garret"
        else:
            roles[r] = loft_what
    garret_done = "garret" in roles.values()
    chamber_done = any(v_ in ("chamber", "loftbed") for v_ in roles.values())
    for n, (where, rect) in enumerate(ups):
        if where == "front":
            add("solar", "hall_up" if form == "townhouse" else "solar", rect, 1)
        elif where == "landing":
            add("landing", "landing" if form != "stall" else "storeloft", rect, 1)
        elif where == "back":
            if not chamber_done:
                add("chamber", "chamber", rect, 1)
                chamber_done = True
            else:
                add(f"storeloft_u{n}", "storeloft", rect, 1)
        else:
            what = roles[rect]
            add(what if what in ("chamber", "garret", "loftbed") else f"{what}_u{n}", what, rect, 1)
    if not chamber_done:
        return None
    add("stairs1", "stairs", g["stair"], 1)

    # ---- the doors ------------------------------------------------------------------------------
    def weight(k):
        return 25.0 if _ROOM[kinds[k]][2] else 1.0

    opens = {k for k in g["opens"] if k in kinds}
    links0, lost0 = th._links(p.rooms, 0, "shop", opens, (), weight)
    if lost0:
        links0, lost0 = th._links(p.rooms, 0, "shop", {k for k in kinds if kinds[k] != "stairs"}, (), weight)
    if lost0:
        links0, lost0 = th._links(p.rooms, 0, "shop", None, (), weight)
    links1, lost1 = th._links(p.rooms, 1, "stairs1", None, (), weight)
    by_rect = {r["key"]: r["rect"] for r in p.rooms}
    grand_span = 2 * castle_doors.half_w("grand") + 2 * castle_doors.JAMB_MARGIN + 0.6
    for a, b in links0 + links1:
        other = b if a == "shop" else (a if b == "shop" else None)
        door = None
        if other in g["grand"] and trade != "barber":
            e = lp._shared_edge(by_rect[a], by_rect[b])
            if e and e[2] >= grand_span:
                door = "grand"         # the open arch from the shop into the work room
        p.link(a, b, door=door)
    p.link("stairs0", "stairs1")
    fr = by_rect["shop"]
    p.entrance("shop", (0.0 - fr[0]) / (fr[2] - fr[0]))
    plan = p.finish(mirrored)

    # ---- the furnishing (written unmirrored, turned with a mirrored plan) ------------------------
    beds_garret = (hc - 1) if garret_done else 0
    beds_chamber = hc - beds_garret
    ctx = {"trade": trade, "w": w, "l": l, "form": form, "party_raw": party_raw, "front_side": bool(g["front_side"]),
           "beds_chamber": beds_chamber, "beds_garret": beds_garret, "hc": hc, "up_lo": g["up"]["y_lo"],
           "cradles": int(cradles or 0)}
    rooms = _programs(plan, kinds, var, ctx)
    # FIT, NOT OVERFLOW (PLAN_D W3; the castle's recurring fault was rooms too small for their furniture): the plan is
    # furnished once on trial (the very fitter and draws its emission uses, keyed on the town and the lot), and a room
    # whose signature pieces found no place takes a humbler part -- a kitchen too small for its fire and its board
    # becomes a store (the solar then keeps the household's pot) -- never a forced piece, never a blocked door.
    missed = _trial_faults(dict(plan, rooms=rooms), tier, vkey, trade)
    lean = False
    bare = set()
    for _round in range(5):
        if not missed:
            break
        swap = sorted({k for k, _n in missed if kinds.get(k) in _HUMBLER})
        strip = sorted({k for k, _n in missed if kinds.get(k) in _STRIPPABLE} - bare)
        if swap:
            for k in swap:
                kinds[k] = _HUMBLER[kinds[k]]
        elif trade == "draper" and not var.get("small_set") and any(k in ("work", "work2") for k, _n in missed):
            # the trade's smaller set piece (the draper's board for his long cutting table)
            var = dict(var, small_set=True)
        elif not lean:
            # SHED THE CLUTTER: the single pieces scattered round the rooms go before the shop gives up its form
            lean = True
        elif strip:
            # a store, a loft or a passage still in the way: emptied to its light (a bare loft, never a blocked door)
            bare |= set(strip)
        else:
            break
        rooms = _programs(plan, kinds, var, ctx, lean=lean, bare=bare)
        missed = _trial_faults(dict(plan, rooms=rooms), tier, vkey, trade)
    return dict(plan, rooms=rooms, capacity=hc, shop_plan=SHOP_PLAN_VERSION, trade=trade, form=form,
                unreachable=sorted(lost0 + lost1), variety=var, lot=lot, missed=missed)


# a room whose signature pieces the fitter found no place for, and the part it takes instead (W3)
_HUMBLER = {"kitchen": "store", "office": "store", "tanyard": "store", "timberyard": "store", "looms": "store"}
# the parts that may be emptied to their light when their pieces still stand in a doorway's way
_STRIPPABLE = ("store", "coal", "storeloft", "drying", "woolloft", "landing", "passage")
# the trade's signature pieces: its work room is not its work room without them (the probes' check)
SIGNATURE = {"smith": {"Forge Hearth", "Anvil", "Quench Tub"}, "baker": {"Bread Oven", "Dough Table"},
             "tailor": {"Table"}, "draper": ({"Refectory Table"}, {"Table"}), "mercer": {"Counting Table"}, "weaver": {"Loom"},
             "tanner": {"Skinning Bench", "Wash Tub"}, "cooper": {"Steam Box", "Brazier"},
             "carpenter": {"Workbench"}, "apothecary": {"Still"}, "jeweler": {"Workbench"},
             "barber": {"Operating Table", "Hearth"}, "scribe": {"Writing Desk"}, "fletcher": {"Fletching Bench"},
             "glass": {"Furnace"}, "potter": {"Furnace"}, "brewer": {"Bread Oven"}}
_HANGINGS = ("Banner", "Tapestry")


def signature_missing(trade, names):
    """The trade's signature pieces not among `names` (its work rooms' pieces), sorted; a trade with alternative sets
    (the draper's long cutting table, or the cutter's board in a small room) misses the first set when it has none."""
    sig = SIGNATURE.get(trade, ())
    alts = sig if isinstance(sig, tuple) else (sig,)
    names = set(names)
    for alt in alts:
        if alt <= names:
            return []
    return sorted(alts[0] - names) if alts else []
_BODY = 0.22                     # a walker's radius (the trial's walk)
_WALL = 0.12                     # half a wall


def _pieces_by_room(plan, nodes, edges, sid="trial"):
    rid = {f"{sid}_{r['key']}": r["key"] for r in plan["rooms"]}
    out = {r["key"]: [] for r in plan["rooms"]}
    owner = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    for n in nodes:
        if n["type"] != "AssetPoint":
            continue
        key = rid.get(owner.get(n["id"]))
        if key is None:
            continue
        blob = n.get("blob") or {}
        yaw = blob.get("yaw")
        face = (math.sin(yaw), math.cos(yaw)) if yaw is not None else None
        out[key].append((n["name"], n["local_x"], n["local_y"], face, bool(blob.get("hang"))))
    return out


def _floor(pieces):
    from db import room_catalog as rc
    return [lz.foot(n, x, y, f) for n, x, y, f, hung in pieces
            if not hung and n not in lz.WALL_FLAT and n not in _HANGINGS and n not in rc._WALL_HUNG]


def _in(s, x, y, m):
    if s.r is not None:
        return math.hypot(x - s.cx, y - s.cy) <= s.r + m
    dx, dy = x - s.cx, y - s.cy
    return abs(dx * s.ux + dy * s.uy) <= s.hd + m and abs(-dx * s.uy + dy * s.ux) <= s.hw + m


def walk_lost(plan, pieces, z, step=0.1):
    """The doors of storey z (the street door's room's with it) a walker cannot reach round the furniture -- from the
    street door on the ground floor, from the stair above: [(a, b)]."""
    from collections import deque
    rooms = [r for r in plan["rooms"] if r["z"] == z]
    if not rooms:
        return []
    by = {r["key"]: r for r in plan["rooms"]}
    shapes = {r["key"]: _floor(pieces[r["key"]]) for r in rooms}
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
    inset = _WALL + _BODY
    grid = bytearray(nx * ny)
    for r in rooms:
        rx1, ry1, rx2, ry2 = r["rect"]
        i0 = max(0, int((rx1 + inset - x0) / step))
        i1 = min(nx - 1, int((rx2 - inset - x0) / step) + 1)
        j0 = max(0, int((ry1 + inset - y0) / step))
        j1 = min(ny - 1, int((ry2 - inset - y0) / step) + 1)
        while i0 <= i1 and x0 + i0 * step < rx1 + inset:
            i0 += 1
        while i1 >= i0 and x0 + i1 * step > rx2 - inset:
            i1 -= 1
        while j0 <= j1 and y0 + j0 * step < ry1 + inset:
            j0 += 1
        while j1 >= j0 and y0 + j1 * step > ry2 - inset:
            j1 -= 1
        if i0 > i1 or j0 > j1:
            continue
        for i in range(i0, i1 + 1):
            base = i * ny
            for j in range(j0, j1 + 1):
                grid[base + j] = 1
        for sh in shapes[r["key"]]:
            ext = (sh.r + _BODY) if sh.r is not None else (abs(sh.hd * sh.ux) + abs(sh.hw * sh.uy) + _BODY)
            exty = (sh.r + _BODY) if sh.r is not None else (abs(sh.hd * sh.uy) + abs(sh.hw * sh.ux) + _BODY)
            si0 = max(i0, int((sh.cx - ext - x0) / step))
            si1 = min(i1, int((sh.cx + ext - x0) / step) + 1)
            sj0 = max(j0, int((sh.cy - exty - y0) / step))
            sj1 = min(j1, int((sh.cy + exty - y0) / step) + 1)
            for i in range(si0, si1 + 1):
                x = x0 + i * step
                base = i * ny
                for j in range(sj0, sj1 + 1):
                    if grid[base + j] and _in(sh, x, y0 + j * step, _BODY):
                        grid[base + j] = 0
    for a, b, dx, dy, kind, horiz in doors:
        hw = castle_doors.half_w(kind) - 0.12
        d_ext = inset + step
        ex, ey = (hw, d_ext) if horiz else (d_ext, hw)
        di0 = max(0, int((dx - ex - x0) / step))
        di1 = min(nx - 1, int((dx + ex - x0) / step) + 1)
        dj0 = max(0, int((dy - ey - y0) / step))
        dj1 = min(ny - 1, int((dy + ey - y0) / step) + 1)
        d_shapes = [sh for k in (a, b) if k for sh in shapes[k]]
        for i in range(di0, di1 + 1):
            x = x0 + i * step
            base = i * ny
            for j in range(dj0, dj1 + 1):
                if grid[base + j]:
                    continue
                y = y0 + j * step
                along, across = (x - dx, y - dy) if horiz else (y - dy, x - dx)
                if abs(along) <= hw and abs(across) <= d_ext:
                    if not any(_in(sh, x, y, _BODY) for sh in d_shapes):
                        grid[base + j] = 1

    def cell(x, y):
        return int(round((x - x0) / step)), int(round((y - y0) / step))

    start_room = by[plan["entrance"]["room"]] if z == 0 else next(r for r in rooms if r["what"] == "stairs")
    if z == 0:
        starts = [cell(plan["entrance"]["x"], plan["entrance"]["y"] + inset + 0.15)]
    else:
        sx1, sy1, sx2, sy2 = start_room["rect"]
        starts = [(i, j) for i in range(nx) for j in range(ny)
                  if sx1 < x0 + i * step < sx2 and sy1 < y0 + j * step < sy2 and grid[i * ny + j]]
    starts = [c for c in starts if 0 <= c[0] < nx and 0 <= c[1] < ny and grid[c[0] * ny + c[1]]][:1]
    if not starts:
        return [("start", start_room["key"])]
    seen = set(starts)
    q = deque(starts)
    while q:
        i, j = q.popleft()
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ni, nj = i + di, j + dj
            if 0 <= ni < nx and 0 <= nj < ny and (ni, nj) not in seen and grid[ni * ny + nj]:
                seen.add((ni, nj))
                q.append((ni, nj))
    lost = []
    for a, b, dx, dy, _k, _h in doors:
        c = cell(dx, dy)
        if not any((c[0] + di, c[1] + dj) in seen for di in range(-2, 3) for dj in range(-2, 3)):
            lost.append((a or "street", b))
    return lost


def keeper_spot(room, cx, cy, fx, fy, others):
    """A place for the keeper to stand behind the counter (centre cx, cy, its front facing fx, fy): a point between its
    back and the wall, within its length, 0.18 m clear of every other piece and 0.2 m of the wall; or None."""
    hd, ha = lz.size_of("Counter")[1], lz.size_of("Counter")[0]
    x1, y1, x2, y2 = room["rect"]
    for d in (0.22, 0.3, 0.4, 0.5, 0.6):
        for along in (0.0, 0.3, -0.3, 0.6, -0.6, 0.9, -0.9):
            if abs(along) > ha:
                continue
            kx = cx - fx * (hd + d) - fy * along
            ky = cy - fy * (hd + d) + fx * along
            if not (x1 + 0.2 < kx < x2 - 0.2 and y1 + 0.2 < ky < y2 - 0.2):
                continue
            if not any(_in(s_, kx, ky, 0.18) for s_ in others):
                return kx, ky
    return None


def counter_sides(room, pieces, door):
    """(customer side reached from the street door, keeper's side clear) of the shop's counter."""
    from collections import deque
    ctr = next(((x, y, f) for n, x, y, f, _h in pieces if n == "Counter"), None)
    if ctr is None or ctr[2] is None:
        return False, False
    cx, cy, (fx, fy) = ctr
    hd = lz.size_of("Counter")[1]
    x1, y1, x2, y2 = room["rect"]
    floor = _floor(pieces)
    others = [s_ for s_ in floor if s_.name not in ("Counter", "Stool")]
    keeper = keeper_spot(room, cx, cy, fx, fy, others) is not None
    gx, gy = cx + fx * (hd + 0.55), cy + fy * (hd + 0.55)
    step, inner = 0.1, 0.17 + 0.25
    nx_, ny_ = int((x2 - x1) / step) + 1, int((y2 - y1) / step) + 1

    def free(i, j):
        x, y = x1 + i * step, y1 + j * step
        return (x1 + inner <= x <= x2 - inner and y1 + inner <= y <= y2 - inner
                and not any(_in(s_, x, y, 0.25) for s_ in floor))

    si, sj = int(round((door[0] - x1) / step)), int(round((door[1] + 0.6 - y1) / step))
    if not (0 <= si < nx_ and 0 <= sj < ny_) or not free(si, sj):
        return False, keeper
    seen, q = {(si, sj)}, deque([(si, sj)])
    while q:
        i, j = q.popleft()
        if math.hypot(x1 + i * step - gx, y1 + j * step - gy) <= 0.45:
            return True, keeper
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (i + di, j + dj)
            if 0 <= n[0] < nx_ and 0 <= n[1] < ny_ and n not in seen and free(*n):
                seen.add(n)
                q.append(n)
    return False, keeper


def _trial_faults(plan, tier, seed, trade):
    """[(room key, what)] the plan's furnishing gets wrong on a dry emission (the very fitter and draws its emission
    uses): a signature piece with no place, the trade's set pieces missing from its work room, the counter's either
    side out of reach, a door no one can walk to round the furniture."""
    nodes, edges = [], []
    made = lp.emit_landmark_interior(plan, nodes, edges, "trial", 0.0, 0.0, 0.0, 0.0, None, occupant=None,
                                     wealth=tier, seed_key=seed)
    faults = list(made["essential"])
    pieces = _pieces_by_room(plan, nodes, edges)
    work = set()
    for r in plan["rooms"]:
        if r["what"] in ("work", "work2"):
            work |= {p_[0] for p_ in pieces[r["key"]]}
    for name in signature_missing(trade, work):
        faults.append(("work", name))
    if trade == "barber" and not any(p_[0] == "Grooming Chair" for p_ in pieces["shop"]):
        faults.append(("shop", "Grooming Chair"))
    shop = next(r for r in plan["rooms"] if r["key"] == "shop")
    cust, keep = counter_sides(shop, pieces["shop"], (plan["entrance"]["x"], plan["entrance"]["y"]))
    if not cust:
        faults.append(("shop", "counter out of reach"))
    if not keep:
        faults.append(("shop", "no room behind the counter"))
    for z in (0, 1):
        for a, b in walk_lost(plan, pieces, z):
            faults += [(k, f"door {a}-{b}") for k in (a, b) if k in pieces]
    faults += [(k, "a piece in a doorway") for k in _doorway_blocked(plan, pieces)]
    return faults


def _doorway_blocked(plan, pieces):
    """The rooms with a floor piece in a doorway's keep-out (the opening the client draws, its own kind's width)."""
    from db import room_catalog as rc
    by = {r["key"]: r for r in plan["rooms"]}
    out = []
    for r in plan["rooms"]:
        pts = []
        for a, b in plan["links"]:
            if r["key"] not in (a, b):
                continue
            o = by[b if a == r["key"] else a]
            if o["z"] != r["z"]:
                continue
            e = lp._shared_edge(r["rect"], o["rect"])
            if e:
                pts.append((e[0], e[1], lp._door_kind(r, o, e[2], plan["door_opts"].get((a, b)))))
        if plan["entrance"]["room"] == r["key"]:
            pts.append((plan["entrance"]["x"], plan["entrance"]["y"], "normal"))
        x1, y1, x2, y2 = r["rect"]
        boxes = []
        for x, y, kind in pts:
            d = {"S": abs(y - y1), "N": abs(y - y2), "W": abs(x - x1), "E": abs(x - x2)}
            nx, ny = lz.FRAME[min(d, key=d.get)][1]
            boxes.append(rc.keepout_box(x, y, nx, ny, castle_doors.half_w(kind) + lz.DOOR_KEEPOUT_MARGIN,
                                        castle_doors.clear_r(kind), opening_hw=castle_doors.half_w(kind)))
        if any(rc.door_blocks(s_, k) for s_ in _floor(pieces[r["key"]]) for k in boxes):
            out.append(r["key"])
    return out


def _programs(plan, kinds, var, ctx, lean=False, bare=()):
    """Every room of the finished plan given its part's zones program (written unmirrored, turned with a mirrored plan),
    its party walls, and -- a part the fit swapped -- its name, style and role."""
    trade, w, l, form = ctx["trade"], ctx["w"], ctx["l"], ctx["form"]
    cooks = any(w_ == "kitchen" for w_ in kinds.values())
    rooms = []
    n_store = 0
    for r in plan["rooms"]:
        what = kinds[r["key"]]
        rect0 = r["rect"]
        if plan["mirrored"]:
            rect0 = (-rect0[2], rect0[1], -rect0[0], rect0[3])      # the unmirrored rect the program is written for
        lsides = _lot_sides(rect0, w, l)
        # (a room whose only outer wall is a neighbour's has no window: lit by its lamps, as a row house's inner rooms
        # were; its fire may still stand on the party wall)
        party = [s for s in ("E", "W") if s in ctx["party_raw"] and s in lsides]
        outer = _outer(rect0, w, l, party)
        void = []
        if r["z"] > 0 and ctx["up_lo"] > -l / 2.0 + 1e-6 and abs(rect0[1] - ctx["up_lo"]) < 1e-6:
            # a loft's front wall looks down into the open roof over the shop, not out of the house: no window or fire on it
            void = ["S"]
        if what == "shop":
            ops = _shop_ops(trade, rect0, var, ctx["front_side"])
        elif what in ("work", "work2"):
            wo = outer or ("N",)
            if what == "work2":
                wo = tuple(s for s in ("N", "E", "W") if s in outer) or ("E",)
            if var["set"] and len(wo) > 1 and "S" not in wo[:2]:
                # the trade's set piece turned to its other outer wall (the forge on the side wall, not the back)
                wo = wo[1:2] + wo[:1] + wo[2:]
            ops = _work_ops(trade, rect0, var, wo)
            if form == "stall" and trade not in ("smith", "baker", "glass", "potter", "brewer", "barber") and _area(rect0) >= 14.0:
                # the stall-house's one fire: the household's pot in the work room (no solar, no kitchen)
                ops.insert(0, lz.hearth(wo + tuple(s for s in ("N", "W", "E") if s not in wo), 0.5,
                                        vignette="hearth_pot", now=(1 if trade == "fletcher" else 2)))
        elif what == "store":
            ops = _store_ops(trade, rect0, var)
        elif what == "coal":
            ops = _coal_ops(rect0, var)
        elif what == "kitchen":
            ops = th._kitchen_ops(rect0)
            ops[0] = lz.hearth(outer + tuple(s for s in ("E", "N", "W", "S") if s not in outer), 0.5,
                               vignette="hearth_pot")
        elif what == "tanyard":
            ops = _tanyard_ops(rect0, var)
        elif what == "timberyard":
            ops = _timberyard_ops(rect0)
        elif what == "looms":
            ops = _looms_ops(rect0, var)
        elif what == "office":
            ops = _office_ops(rect0, var)
        elif what == "yard":
            ops = _yard_ops(trade, rect0, var)
        elif what in ("solar", "hall_up"):
            ops = _solar_ops(trade, rect0, var, not cooks, hall=(what == "hall_up"))
        elif what == "chamber":
            ops = _chamber_ops(rect0, var, ctx["beds_chamber"])
            if ctx.get("cradles", 0) > 0:
                ops.append(lz.wall("Cradle", "S", 0.35))
        elif what == "loftbed":
            ops = _garret_ops(rect0, var, ctx["hc"])
            if ctx.get("cradles", 0) > 0 and "chamber" not in kinds.values():
                ops.append(lz.wall("Cradle", "S", 0.35))
        elif what == "garret":
            ops = _garret_ops(rect0, var, ctx["beds_garret"])
        elif what == "storeloft":
            ops = _loft_ops(rect0, var)
        elif what == "drying":
            ops = _drying_ops(rect0, var)
        elif what == "woolloft":
            ops = _woolloft_ops(rect0, var)
        elif what in ("stairs", "landing"):
            ops = _stair_ops(rect0, var)
        elif what == "passage":
            ops = _passage_ops(rect0, var)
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
        if what == "store" and r["z"] == 0:
            n_store += 1
        if skind != r["kind"]:
            # (a part swapped by the fit: its name, its style and its role follow it)
            room.update(name=_name(trade, what, what == "store" and n_store > 1), kind=skind, role=role,
                        style=dict(r["style"], kind=skind, floor=_FLOOR.get(what, r["style"].get("floor"))))
        if party:
            # a row neighbour's wall: no window in it, though a fire may stand on its stack (landmark_zones `party`)
            room["party"] = sorted(set(party))
        if void:
            # a loft's open side over the shop below: neither a window wall nor a fire wall (landmark_zones `void`)
            room["void"] = sorted(set(void))
        rooms.append(room)
    return rooms


def _passage_ops(rect, v):
    """The side passage: its light on the wall, a water butt or a broom by its wall (never across it)."""
    return [lz.light("Rushlight Holder" if v["wealth"] == "poor" else "Lantern", "E", 0.5),
            lz.wall("Water Butt", "E", 0.9)]


def _yard_ops(trade, rect, v):
    if trade == "tanner":
        return _tanyard_ops(rect, v)
    if trade == "carpenter":
        return _timberyard_ops(rect)
    if trade == "cooper":
        return [lz.group("staves", ("N", "W", "E"), 0.4), lz.group("casks", ("N", "E", "W"), 0.7),
                lz.scatter(("Barrel", "Barrel", "Crate"), _n(rect, 9.0, 1, 3)), lz.light("Lantern", "S", 0.5)]
    if trade == "brewer":
        return [lz.group("casks", ("N", "W", "E"), 0.4),
                lz.scatter(("Beer Barrel", "Water Butt", "Barrel", "Crate"), _n(rect, 8.0, 2, 4)),
                lz.light("Lantern", "S", 0.5)]
    # the smith's yard: the coal, the iron, the water
    return [lz.group("iron", ("N", "W", "E"), 0.4),
            lz.scatter(("Charcoal Bin", "Water Butt", "Crate", "Grindstone"), _n(rect, 8.0, 2, 4)),
            lz.light("Lantern", "S", 0.5)]


def emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle, elevation, parent_id,
         wealth=None, headcount=None, lot=None, cradles=0):
    """generate_house_interior's shop branch: the plan emitted into new_nodes / new_edges (landmark_plans' emitter: the
    same Room / Window / AssetPoint shapes and edges every interior has). Returns the emitter's summary (with the
    `form`), or None when this kind has no plan here or the lot is too small (the caller keeps its own kit). `parent_id`
    is the town: the shop's form, arrangement and its furnishing's draws are keyed on it and the lot, never on the
    structure's uuid. `lot` (lot_context, handed over by a v2 town's raise) lets the plan read its corner and its yard
    and makes the furnishing the house's means (house_means); without it the town's tier furnishes it, as before."""
    if subcategory not in SHOP_KINDS:
        return None
    lk = th.lot_key(local_x, local_y)
    vkey = f"{parent_id}|{lk}" if parent_id else lk
    tier = wealth if wealth in th.WEALTH_TIERS else None
    if lot is not None:
        # only with the lot's facts: without them a small lot would demote a middling house to poor (a rushlight
        # in a smith's that is not poor - fittings_probe F8); orchestrator kept the original rule, 11-15
        tier = house_means(SHOP_KINDS[subcategory], tier or "middling", float(w), float(l), vkey)
    plan = plan_town_shop(subcategory, structure_id, w, l, headcount, mirror_key=lk, town_key=parent_id or None,
                          wealth=tier, lot=lot, cradles=cradles)
    if plan is None:
        return None
    issues = lp.validate_plan(plan)
    if issues:
        print(f"[town_shop] WARNING {subcategory} ({structure_id}): {'; '.join(issues)}")
    start = len(new_nodes)
    made = lp.emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x), float(local_y),
                                     float(angle or 0.0), float(elevation or 0.0), parent_id,
                                     occupant=None, wealth=plan["variety"]["wealth"],
                                     seed_key=vkey)   # (the key the plan's fit was tried on)
    for n in new_nodes[start:]:
        if n.get("type") == "Room":
            n["blob"]["shop_plan"] = SHOP_PLAN_VERSION
            n["blob"]["shop_form"] = plan["form"]
            pk = n["blob"].get("plan_key")
            if pk == "shop":
                # the shop front: presence_seed stands the master at his counter by day
                n["blob"]["shop_room"] = True
            elif pk in ("work", "work2"):
                # the trade's work room: presence_seed stands the master's hands here by day (the master at his counter)
                n["blob"]["work_room"] = True
    made["form"] = plan["form"]
    return made
