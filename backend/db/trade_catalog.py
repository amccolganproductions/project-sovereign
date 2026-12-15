"""
trade_catalog.py — the goods of 1066, priced in silver pence.

The religion_catalog discipline: pure data + pure functions, no kuzu, no
I/O, keys are FOREVER (worlds persist them). Prices come from the epic's
anchor table (Regia Anglorum / Domesday-era valuations): a labourer earns
1-2d a day, a sword is a month's wages, a mail shirt a year's.

M0 ships the GOODS table so item values can be sanity-checked against real
anchors. M2 (Market Day) adds SHOP_STOCK / BUYS / price functions / tills.
"""

from db import econ_catalog as _ec

# Classes drive shop buy-back routing (M2) and price bias by county wealth.
CLS_FOOD = "food"
CLS_LIVESTOCK = "livestock"
CLS_TOOL = "tool"
CLS_ARMS = "arms"
CLS_CLOTH = "cloth"
CLS_LUXURY = "luxury"
CLS_WARES = "wares"
CLS_LODGING = "lodging"      # a bed for the night: priced like wares (no food bias)
CLS_BULK = "bulk"

# good_key: (display name, base price in pence, class)
GOODS = {
    # -- food & drink ------------------------------------------------------
    "loaf": ("Bread, a day's baking", 1, CLS_FOOD),
    "flour_peck": ("Flour, a peck", 1, CLS_FOOD),
    "ale_gallon": ("Ale, a gallon", 1, CLS_FOOD),
    "cheese_wheel": ("A wheel of cheese", 4, CLS_FOOD),
    "salt_fish": ("Salt fish, a bundle", 3, CLS_FOOD),
    "honey_pot": ("A pot of honey", 5, CLS_FOOD),
    "meat_pie": ("A hot meat pie", 2, CLS_FOOD),
    "honey_cake": ("A honey cake", 2, CLS_FOOD),
    "provisions_day": ("Road provisions, one person-day", 2, CLS_FOOD),
    "wine_bottle": ("Bottle of wine", 6, CLS_FOOD),
    "spiced_wine": ("Spiced wine", 10, CLS_FOOD),
    "honey_mead": ("Bottle of mead", 4, CLS_FOOD),
    "strong_cordial": ("Cordial flask", 12, CLS_FOOD),
    # What the wild gives for the finding (Open Country, phase 6): foraged and
    # fished, not baked or bought, so a farthing's worth to a penny's. Money here
    # is whole pence, so each is 1d. They are never stocked by any counter
    # (SHOP_STOCK) -- only found -- but every counter that buys food buys them.
    "berries": ("Wild berries, a handful", 1, CLS_FOOD),
    "nuts": ("Nuts, a handful", 1, CLS_FOOD),
    "mushrooms": ("Mushrooms, picked", 1, CLS_FOOD),
    "herbs": ("Wild herbs, a bunch", 1, CLS_FOOD),
    "fresh_fish": ("A fresh fish", 1, CLS_FOOD),
    # -- livestock ---------------------------------------------------------
    "hen": ("A laying hen", 1, CLS_LIVESTOCK),
    "sheep": ("A ewe", 10, CLS_LIVESTOCK),
    "pig": ("A pig", 20, CLS_LIVESTOCK),
    "cow": ("A milch cow", 66, CLS_LIVESTOCK),
    "ox": ("A plough ox", 72, CLS_LIVESTOCK),
    "riding_horse": ("A riding horse", 240, CLS_LIVESTOCK),
    # -- tools & hardware --------------------------------------------------
    "knife": ("A good knife", 15, CLS_TOOL),
    "tools": ("Small tools of a trade", 8, CLS_TOOL),
    "spade": ("A spade", 4, CLS_TOOL),
    "iron_pot": ("An iron pot", 10, CLS_TOOL),
    "saddle": ("Saddle and tack", 30, CLS_TOOL),
    # -- arms & armour -----------------------------------------------------
    "arrows": ("Arrows, a sheaf", 6, CLS_ARMS),
    "bow": ("A hunting bow", 30, CLS_ARMS),
    "spear": ("A spear", 33, CLS_ARMS),
    "shield": ("A round shield", 55, CLS_ARMS),
    "sword": ("A sword", 84, CLS_ARMS),
    "mail_shirt": ("A mail shirt", 530, CLS_ARMS),
    "helm": ("An iron helm", 636, CLS_ARMS),
    # -- cloth & leather ---------------------------------------------------
    "shoes": ("Leather shoes", 6, CLS_CLOTH),
    "tunic": ("A good tunic", 8, CLS_CLOTH),
    "cloak_wool": ("A wool cloak", 12, CLS_CLOTH),
    "hide": ("A tanned hide", 5, CLS_CLOTH),
    "ribbon_favor": ("A dyed silk ribbon", 4, CLS_CLOTH),
    # -- wares -------------------------------------------------------------
    "candles": ("Tallow candles, a dozen", 2, CLS_WARES),
    "parchment": ("Parchment, a skin", 4, CLS_WARES),
    "rope": ("Rope, a coil", 3, CLS_WARES),
    "pottery": ("Pots and crockery", 3, CLS_WARES),
    "barrel": ("A barrel", 8, CLS_WARES),
    "timber": ("Worked timber, a load", 6, CLS_WARES),
    "herbal_salve": ("A jar of herbal salve", 6, CLS_WARES),
    "simples_tonic": ("A phial of simples", 8, CLS_WARES),
    "wild_simples": ("Wild simples, a bundle", 2, CLS_WARES),
    "fen_nightshade": ("Fen nightshade, a sprig", 4, CLS_WARES),
    "grave_moss": ("Grave moss, a tuft", 4, CLS_WARES),
    "ink_vial": ("A vial of iron-gall ink", 5, CLS_WARES),
    "painted_comb": ("A carved bone comb", 5, CLS_WARES),
    # -- luxury ------------------------------------------------------------
    "glass_cup": ("A glass cup", 40, CLS_LUXURY),
    "silver_ring": ("A silver ring", 60, CLS_LUXURY),
    "arm_ring": ("A silver arm-ring", 60, CLS_LUXURY),
    "scented_oil": ("A phial of scented oil", 14, CLS_LUXURY),
    "amber_brooch": ("An amber cloak-pin", 24, CLS_LUXURY),
    "spiced_cloves": ("A packet of cloves", 18, CLS_LUXURY),
    # -- bulk commodities (finances II, D5; commodities Wave 1/2) ----------
    # Bulk goods are never stocked by a counter's SHOP_STOCK and never bought by BUYS;
    # they move only as LOTS carried by merchant trains or the lord (finances II, D5), and sell through sell_lot, not sell.
    # Every econ_catalog.GOODS entry is registered below from its single source of truth.
}

_BULK_NAMES = {
    "grain_sack": "Grain, a sack",
    "fresh_fish_load": "Fresh fish, a load",
    "salt_sack": "Salt, a sack",
    "wool_sack": "Wool, a sack",
    "timber_load": "Timber, a cart-load",
    "stone_load": "Stone, a cart-load",
    "ore_load": "Ore, a cart-load",
    "flour_sack": "Flour, a sack",
    "ale_cask": "Ale, a cask",
    "fish_barrel": "Salt fish, a barrel",
    "charcoal_load": "Charcoal, a cart-load",
    "iron_bar": "Iron, a bar",
    "cloth_bolt": "Cloth, a bolt",
    "bread_batch": "Bread, a batch",
    "tools_crate": "Tools, a crate",
    "arms_crate": "Arms, a crate",
}


def _bulk_entry(key, spec):
    disp = _BULK_NAMES.get(key) or (
        f"{str(spec[0]).capitalize()}, a {key.rsplit('_', 1)[-1]}"
        if "_" in key else str(spec[0]).capitalize()
    )
    return (disp, int(spec[1]), CLS_BULK)


for _k, _spec in _ec.GOODS.items():
    GOODS[_k] = _bulk_entry(_k, _spec)


def _sync_econ_good(key):
    if key in _ec.GOODS:
        GOODS[key] = _bulk_entry(key, _ec.GOODS[key])


def good_name(key):
    if key not in GOODS and key in _ec.GOODS:
        _sync_econ_good(key)
    return GOODS[key][0]


def good_price(key):
    """Base anchor price in pence (before local variation, M2)."""
    if key in _ec.GOODS:
        _sync_econ_good(key)
        return int(_ec.GOODS[key][1])
    return GOODS[key][1]


def good_class(key):
    if key not in GOODS and key in _ec.GOODS:
        _sync_econ_good(key)
    return GOODS[key][2]


# How much HUNGER one of a good fills when it is eaten from the satchel
# (POST /api/inventory/eat -> needs.eat(hunger=...)). The ONE place: a meal at the
# board fills needs.EAT_HUNGER (40), a loaf here fills less than a whole meal.
# Only the goods named here can be eaten: ale_gallon is food-CLASS but a drink, and
# provisions_day (a person-day of road food) is never minted as an item.
FOOD_VALUE = {
    "loaf": 25, "cheese_wheel": 30, "salt_fish": 20, "honey_pot": 15,
    "meat_pie": 28, "honey_cake": 18, "provisions_day": 40,
    "berries": 8, "nuts": 10, "mushrooms": 8, "herbs": 4, "fresh_fish": 22,
}

# Physical drink bottles backed by macro wine/ale casks (RETAIL_OF).
BOTTLE_GOODS = frozenset({"wine_bottle", "spiced_wine", "honey_mead", "strong_cordial"})
BOTTLE_CUPS = {"wine_bottle": 4, "spiced_wine": 4, "honey_mead": 4, "strong_cordial": 6}
PRICE_BLEND = {"spiced_wine": ("spice_box", 0.4)}


def food_value(key):
    """Hunger points one of this good fills when eaten, or 0 if it is no food
    the satchel can eat."""
    return int(FOOD_VALUE.get(key, 0)) if key in GOODS else 0


# ---------------------------------------------------------------------------
# M2 — Market Day: what each counter keeps, buys, and holds in the till.
# Keys are the EXACT charter subcategories placeholder_generator.OCCUPATIONS
# uses, so every shop's master already exists (or materializes) by name.
# ---------------------------------------------------------------------------

SHOP_STOCK = {
    "Blacksmith": [("knife", 3), ("tools", 4), ("spade", 3), ("iron_pot", 2),
                   ("spear", 2), ("sword", 1), ("shield", 2),
                   ("mail_shirt", 1), ("helm", 2)],
    "Smithy": [("knife", 3), ("tools", 4), ("spade", 2), ("spear", 2),
               ("shield", 1), ("mail_shirt", 1), ("helm", 1)],
    "Bakery": [("loaf", 20), ("provisions_day", 10)],
    "Tavern": [("ale_gallon", 12), ("provisions_day", 6), ("wine_bottle", 4),
               ("spiced_wine", 2), ("honey_mead", 4), ("strong_cordial", 2)],
    # The city's Great Tavern (a Voronoi lot's own charter_subcategory, and the primary venue
    # lodging picks in every City): a house that takes rent and meals keeps a till.
    "Great Tavern": [("ale_gallon", 16), ("provisions_day", 12), ("wine_bottle", 6),
                     ("spiced_wine", 4), ("honey_mead", 4), ("strong_cordial", 3)],
    "Inn": [("ale_gallon", 10), ("provisions_day", 10), ("wine_bottle", 4),
            ("spiced_wine", 2), ("honey_mead", 4), ("strong_cordial", 2)],
    "Weaver": [("cloak_wool", 3), ("tunic", 4)],
    "Tanner": [("hide", 6), ("shoes", 4)],
    "Cooper": [("barrel", 5)],
    "Carpenter": [("timber", 6), ("barrel", 2)],
    "Jeweler": [("silver_ring", 2), ("arm_ring", 2), ("glass_cup", 1)],
    # The clothiers (Living Towns, buying clothes). Their real shelf is the week's rolled
    # garments (SHOP_GARMENT_SHELVES, on blob["clothes"]); these are the plain staples every
    # counter can also sell, so the entry is never empty (holy_shop_probe reads [0][0] of
    # every counter's list; probe_finances asserts every good is in GOODS and every counter
    # buys). tunic / cloak_wool / shoes are wearable garments now (arms.CLOTHES_GOODS).
    "Tailor": [("tunic", 2), ("cloak_wool", 2)],
    "Draper": [("cloak_wool", 2)],
    "Mercer": [("tunic", 1)],
    "Scribe": [("parchment", 6), ("candles", 4)],
    "Fletcher": [("arrows", 8), ("bow", 2)],
    "Glassblower": [("glass_cup", 3)],
    "Potter": [("pottery", 8)],
    "Brewery": [("ale_gallon", 20)],
    "Stables": [("riding_horse", 2), ("saddle", 2)],
    "Granary": [("provisions_day", 30)],
    "Storehouse": [("provisions_day", 20), ("rope", 4), ("candles", 6)],
    "Fish Market": [("salt_fish", 10)],
    "Apiary": [("honey_pot", 4)],
    "Alchemist": [("herbs", 8), ("herbal_salve", 4), ("simples_tonic", 3),
                  ("scented_oil", 2), ("ink_vial", 4), ("candles", 6),
                  ("honey_pot", 3), ("glass_cup", 2)],
    "Farmstead": [("hen", 6), ("cheese_wheel", 2), ("provisions_day", 8)],
    "Watermill": [("flour_peck", 24), ("provisions_day", 8)],
    "Windmill": [("flour_peck", 24), ("provisions_day", 8)],
    "Market": [("loaf", 10), ("ale_gallon", 6), ("cheese_wheel", 4),
               ("salt_fish", 4), ("hen", 8), ("sheep", 3), ("pig", 2),
               ("provisions_day", 20), ("cloak_wool", 2), ("tunic", 2),
               ("candles", 6), ("rope", 3), ("pottery", 4),
               ("wine_bottle", 4), ("spiced_wine", 2)],
}

# BUYING AT A STALL (Living Towns WP-M2, M1). A stall is a FACE on the Market's own counter (one
# store, never a second inventory): each seller stood behind a stall keeps one of these lines for
# the day, a stable pick by her id and the date (stall_line). Every key is a real
# SHOP_STOCK["Market"] key, and between them the groups cover every Market staple.
MARKET_STALL_GROUPS = (
    ("bread", ("loaf", "provisions_day")),
    ("ale", ("ale_gallon", "wine_bottle", "spiced_wine")),
    ("dairy and fowl", ("cheese_wheel", "hen")),
    ("fish", ("salt_fish",)),
    ("cloth", ("tunic", "cloak_wool")),
    ("candles and rope", ("candles", "rope")),
    ("pottery", ("pottery",)),
    ("beasts", ("sheep", "pig")),
)

STALL_EXTRA_GOODS = {
    "bread": ("meat_pie", "honey_cake"), "ale": ("honey_pot", "honey_mead", "strong_cordial"),
    "dairy and fowl": ("honey_pot", "berries", "nuts"), "fish": ("fresh_fish",),
    "cloth": ("shoes", "ribbon_favor"), "candles and rope": ("herbs", "herbal_salve", "painted_comb"),
    "pottery": ("iron_pot", "knife", "tools"), "beasts": ("hide", "saddle"),
}
STALL_LABELS = {
    "bread": "Baker's Stall", "ale": "Ale & Cider Stall", "dairy and fowl": "Dairy & Produce Stall",
    "fish": "Fishmonger's Stall", "cloth": "Cloth & Garments Stall", "candles and rope": "Herbs & Chandler's Stall",
    "pottery": "Pots & Ironware Stall", "beasts": "Livestock & Tack Stall",
    "peddler": "Peddler's Stall", "warden": "Market Warden's Post", "visiting": "Visiting Trader's Stall",
}
STALL_BUYS = {
    "bread": {CLS_FOOD}, "ale": {CLS_FOOD}, "dairy and fowl": {CLS_FOOD, CLS_LIVESTOCK}, "fish": {CLS_FOOD},
    "cloth": {CLS_CLOTH}, "candles and rope": {CLS_WARES, CLS_FOOD}, "pottery": {CLS_WARES, CLS_TOOL},
    "beasts": {CLS_LIVESTOCK, CLS_TOOL}, "peddler": {CLS_WARES, CLS_CLOTH, CLS_LUXURY, CLS_TOOL},
    "visiting": {CLS_LUXURY, CLS_CLOTH, CLS_WARES, CLS_TOOL, CLS_FOOD},
    "warden": {CLS_FOOD, CLS_LIVESTOCK, CLS_CLOTH, CLS_WARES, CLS_TOOL, CLS_LUXURY},
}
PEDDLER_STALL_GOODS = ("ribbon_favor", "painted_comb", "herbs", "knife", "candles", "honey_cake", "herbal_salve")
VISITING_CURIO_GOODS = ("spiced_cloves", "amber_brooch", "scented_oil", "glass_cup", "silver_ring",
                        "ribbon_favor", "painted_comb", "shoes", "honey_pot",
                        "spiced_wine", "strong_cordial")


def stall_goods_for_group(group):
    """Retail GOODS keys carried by a thematic stall group (core Market keys + extras)."""
    base = list(dict(MARKET_STALL_GROUPS).get(group, ()))
    return base + [k for k in STALL_EXTRA_GOODS.get(group, ()) if k in GOODS and k not in base]


def stall_line(cid, day_ord):
    """The goods (Market keys) the seller `cid` keeps at her stall on day `day_ord`: one group of
    MARKET_STALL_GROUPS by a stable hash of her id and the date. Pure."""
    import zlib
    h = zlib.crc32(f"stall|{cid}|{int(day_ord)}".encode())
    return list(MARKET_STALL_GROUPS[h % len(MARKET_STALL_GROUPS)][1])


# A VISITING MERCHANT'S STALL (WP-M3): his train's cargo is an econ_catalog bulk good (grain_sack,
# wool_sack...), none of which is a Market shelf key, so the stall he keeps while he stays shows the
# retail goods of the same kind from the Market's own counter (one store; the coin goes to its till).
# Every value is real SHOP_STOCK["Market"] keys.
CARGO_TO_STALL_GOODS = {
    "grain_sack": ("loaf", "provisions_day"),
    "flour_sack": ("loaf", "provisions_day"),
    "bread_batch": ("loaf", "provisions_day"),
    "ale_cask": ("ale_gallon",),
    "wine_cask": ("wine_bottle", "spiced_wine"),
    "fish_barrel": ("salt_fish",),
    "fresh_fish_load": ("salt_fish",),
    "spice_box": ("salt_fish",),
    "cloth_bolt": ("tunic", "cloak_wool"),
    "wool_sack": ("tunic", "cloak_wool"),
    "furs_bale": ("cloak_wool",),
    "timber_load": ("rope", "candles", "pottery"),
    "tools_crate": ("rope", "candles", "pottery"),
    "iron_bar": ("rope", "candles", "pottery"),
    "salt_sack": ("rope", "candles", "pottery"),
    "stone_load": ("rope", "candles", "pottery"),
    "ore_load": ("rope", "candles", "pottery"),
    "charcoal_load": ("rope", "candles", "pottery"),
    "arms_crate": ("rope", "candles", "pottery"),
}


def stall_for_cargo(good):
    """The Market keys a staying merchant of `good` keeps at his stall. Pure; an unknown good gets
    the pottery stall (always a Market key)."""
    return list(CARGO_TO_STALL_GOODS.get(str(good or ""), ("pottery",)))


# MARKET DAY FILLS THE STALLS (WP-M2, M2): on the town's market day the Market counter lists an
# EXTRA of these food goods beside the weekly shelf (blob["market_day"], trade_engine), the village
# carts come in. hen is livestock, kept here because the carts bring fowl.
MARKET_DAY_GOODS = ("loaf", "ale_gallon", "cheese_wheel", "salt_fish", "hen")

LOT_UNITS = 10            # one bulk commodity lot = 10 commodity units
CARRY_LOTS_MAX = 4         # max lots a party's wains can carry

# Commodities Wave 1 (D1 / P3): retail goods that map onto county-store
# commodities. Pottery, rings, candles, parchment, livestock, etc. stay pure
# SHOP_STOCK as today.
RETAIL_OF = {
    "loaf": "bread_batch",
    "flour_peck": "flour_sack",
    "provisions_day": "flour_sack",
    "ale_gallon": "ale_cask",
    "wine_bottle": "wine_cask",
    "spiced_wine": "wine_cask",
    "honey_mead": "ale_cask",
    "strong_cordial": "wine_cask",
    "salt_fish": "fish_barrel",
    "knife": "tools_crate",
    "tools": "tools_crate",
    "spade": "tools_crate",
    "iron_pot": "tools_crate",
    "spear": "arms_crate",
    "sword": "arms_crate",
    "arrows": "arms_crate",
    "tunic": "cloth_bolt",
    "cloak_wool": "cloth_bolt",
    "timber": "timber_load",
    "barrel": "timber_load",
}

# Fallback chains for food/drink retail goods (D1: loaf, provisions_day ->
# bread/flour/grain; ale -> ale/grain; salt_fish -> salt fish/fresh fish).
RETAIL_CHAIN = {
    "loaf": ("bread_batch", "flour_sack", "grain_sack"),
    "provisions_day": ("flour_sack", "bread_batch", "grain_sack"),
    "ale_gallon": ("ale_cask", "grain_sack"),
    "salt_fish": ("fish_barrel", "fresh_fish_load"),
}

# How many retail units one commodity unit makes (keyed by both commodity key
# and retail good key, which are disjoint sets).
RETAIL_UNITS = {
    # Commodity keys
    "bread_batch": 40,
    "flour_sack": 30,
    "grain_sack": 25,
    "ale_cask": 20,
    "wine_cask": 12,
    "fish_barrel": 10,
    "fresh_fish_load": 15,
    "tools_crate": 20,
    "arms_crate": 25,
    "cloth_bolt": 10,
    "timber_load": 10,
    # Retail good keys
    "loaf": 40,
    "flour_peck": 30,
    "provisions_day": 30,
    "ale_gallon": 20,
    "wine_bottle": 12,
    "spiced_wine": 12,
    "honey_mead": 16,
    "strong_cordial": 10,
    "salt_fish": 10,
    "knife": 20,
    "tools": 20,
    "spade": 20,
    "iron_pot": 20,
    "spear": 25,
    "sword": 25,
    "arrows": 25,
    "tunic": 10,
    "cloak_wool": 10,
    "timber": 10,
    "barrel": 10,
}


def retail_commodity(good_key):
    """Primary commodity key backing a retail good, or None."""
    return RETAIL_OF.get(good_key)


def retail_units(key):
    """How many retail units one unit of `key` (commodity or retail key) makes."""
    if key in RETAIL_UNITS:
        return int(RETAIL_UNITS[key])
    comm = RETAIL_OF.get(key)
    return int(RETAIL_UNITS.get(comm, 1)) if comm else 1


FOOD_BAND_MULT = {
    _ec.BAND_PLENTY: 1.0, _ec.BAND_ENOUGH: 1.0,
    _ec.BAND_LEAN: 0.6, _ec.BAND_DEARTH: 0.2, _ec.BAND_FAMINE: 0.0,
}
# Extensible macro backing for unbacked retail foods/livestock: good -> (price_anchors, band_scale).
MACRO_BACKING = {
    "cheese_wheel": (("grain_sack", "bread_batch"), True), "meat_pie": (("bread_batch", "flour_sack", "grain_sack"), True),
    "honey_cake": (("flour_sack", "bread_batch", "grain_sack"), True), "honey_pot": (("grain_sack",), True),
    "hen": (("grain_sack",), True), "sheep": (("grain_sack", "wool_sack"), True),
    "pig": (("grain_sack",), True), "fresh_fish": (("fresh_fish_load", "fish_barrel"), True),
}

# What each counter BUYS back, by good class. Selling loot is a routing
# decision: mail goes to the smith or the market warden, never the bakery.
BUYS = {
    "Blacksmith": {CLS_ARMS, CLS_TOOL},
    "Smithy": {CLS_ARMS, CLS_TOOL},
    "Bakery": {CLS_FOOD},
    "Tavern": {CLS_FOOD},
    "Great Tavern": {CLS_FOOD},
    "Inn": {CLS_FOOD},
    "Weaver": {CLS_CLOTH},
    "Tanner": {CLS_CLOTH, CLS_LIVESTOCK},
    "Cooper": {CLS_WARES},
    "Carpenter": {CLS_WARES},
    "Jeweler": {CLS_LUXURY},
    "Tailor": {CLS_CLOTH},
    "Draper": {CLS_CLOTH, CLS_LUXURY},
    "Mercer": {CLS_CLOTH, CLS_LUXURY},
    "Scribe": {CLS_WARES},
    "Fletcher": {CLS_ARMS},
    "Glassblower": {CLS_LUXURY, CLS_WARES},
    "Potter": {CLS_WARES},
    "Brewery": {CLS_FOOD},
    "Stables": {CLS_LIVESTOCK},
    "Granary": {CLS_FOOD},
    "Storehouse": {CLS_FOOD, CLS_WARES},
    "Fish Market": {CLS_FOOD},
    "Apiary": {CLS_FOOD},
    "Alchemist": {CLS_FOOD, CLS_WARES, CLS_LUXURY},
    "Farmstead": {CLS_FOOD, CLS_LIVESTOCK},
    "Watermill": {CLS_FOOD},
    "Windmill": {CLS_FOOD},
    "Market": {CLS_FOOD, CLS_LIVESTOCK, CLS_CLOTH, CLS_WARES, CLS_TOOL,
               CLS_LUXURY},
}

SELL_RATE = 0.6            # a counter pays this share of its asking price
NO_KEY_SELL_SUBCATS = {"Market", "Jeweler"}   # take odd goods with no key
# A manuscript (an ItemNode whose blob kind is "book", minted by commissions.collect) has no good
# key; the Scribe, who makes them, buys them back - and ONLY a book: every other keyless odd
# ware is still refused there (towns-m2m6 F5).
BOOK_BUYER_SUBCATS = {"Scribe"}

# The fence (M5): some tavern keepers quietly buy what honest counters
# refuse — anything, hot or not, at a vicious discount. Which taverns is
# h01-keyed per structure, forever.
FENCE_P = 0.6              # share of taverns that keep a back door
FENCE_RATE = 0.3           # of an item's value, no questions asked
ROUND_PENCE_PER_HEAD = 1   # stand a round: 1d a head, cap below
ROUND_CAP_PENCE = 12
ROUND_OPINION = 1          # each commoner present warms a little

# Battlefield spoils (M4 mints from this; lawful provenance, every counter
# that buys the class will take them).
SPOILS = [
    ("arm_ring", 0.40),
    ("sword", 0.30),
    ("riding_horse", 0.10),
    ("mail_shirt", 0.05),
]

# Master-of-trade personal wealth bands (pence) — seeded when a shop first
# opens its counter; the till is the business, this is the man.
MERCHANT_WEALTH = {
    "humble": (20, 60),
    "middling": (60, 240),
    "prosperous": (240, 720),
    "rich": (720, 2400),
}
TRADE_WEALTH_CLASS = {
    "Potter": "humble", "Fletcher": "humble", "Weaver": "humble",
    "Apiary": "humble", "Farmstead": "humble", "Fish Market": "humble",
    "Tailor": "middling", "Draper": "prosperous", "Mercer": "prosperous",
    "Barber-Surgeon": "middling",
    "Bakery": "middling", "Cooper": "middling", "Tanner": "middling", "Alchemist": "middling",
    "Brewery": "middling", "Carpenter": "middling", "Scribe": "middling",
    "Glassblower": "middling", "Granary": "middling", "Storehouse": "middling",
    "Watermill": "middling", "Windmill": "middling",
    "Blacksmith": "prosperous", "Smithy": "prosperous",
    "Stables": "prosperous", "Tavern": "prosperous", "Inn": "prosperous",
    "Great Tavern": "prosperous",
    "Market": "prosperous",
    "Jeweler": "rich", "Bank": "rich", "Guildhall": "rich",
}

# Till seeds (pence) by settlement type; the Market warden keeps the
# deepest box. × county wealth_mult at seed time.
TILL_SEED = {"Village": 120, "Town": 300, "City": 600}
TILL_SEED_MARKET = {"Village": 300, "Town": 900, "City": 2400}


# ---------------------------------------------------------------------------
# Buying clothes (Living Towns): the garment shelves. Each clothier rolls a handful of
# concrete garment instances every week (db/clothes_shop.py; stored on the structure blob's
# "clothes" key, NEVER inside blob["shop"], which econ_counter_probe pins to four keys).
# The pools are outfit_catalogue.CATALOGUE keys (clothes_shop_probe checks every one).
# "stations" is the roller's law for the shelf (its sumptuary ceiling and cloth floor): the
# BUYER is checked against his own station when he buys, never against these.
# ---------------------------------------------------------------------------
SHOP_GARMENT_SHELVES = {
    # leather goods only: the user's spec, "weavers and tanners sell basic ready-made wear"
    "Tanner": {"n": 4, "stations": ("commoner",), "trim": False,
               "pool": ("turnshoes", "ankle_boots", "riding_boots", "waist_belt", "hip_belt",
                        "leather_pouch", "belt_pouch",
                        # 2026-12-10
                        "studded_belt", "penner", "hunting_horn")},
    "Weaver": {"n": 6, "stations": ("commoner",), "trim": False,
               "pool": ("shirt", "chemise", "braies", "peasant_tunic", "cote", "kirtle", "hose",
                        "stockings", "liripipe_hood", "travel_cloak",
                        # 2026-12-10
                        "kerchief", "felt_cap", "leg_wraps", "short_cloak")},   # a child's tunic is cut to measure, as the girl's kirtle
    # cut garments, cloth up to tier 2
    "Tailor": {"n": 8, "stations": ("merchant",), "trim": True,
               "pool": ("cotehardie", "doublet", "kirtle", "houppelande", "mantle", "chaperon",
                        "bycocket", "joined_hose", "poulaines", "girdle", "hip_belt",
                        "almoner_purse", "surcoat_sideless",
                        # 2026-12-10: new everyday pieces, and three of the shop-only
                        # fancy ones (outfit_catalogue.SHOP_ONLY) in the cloth a
                        # merchant's shelf may hold
                        "long_gown", "buttoned_gown", "beaver_hat", "goffered_veil", "pilgrim_hat",
                        "pigeon_pourpoint", "trained_gown", "dagged_houppelande")},
    # the Draper's silk and velvet is made to measure (commissions); his shelf holds nothing
    "Draper": {"n": 0, "stations": ("noble",), "trim": True, "pool": ()},
    # the city Mercer keeps two tier-4 showpieces under glass: a cloth-of-gold piece is refused
    # to anyone below the royal station, on the shelf, so the law is seen
    "Mercer": {"n": 0, "stations": ("royal",), "trim": True, "pool": (),
               "showpieces": 2,
               "showpiece_pool": ("houppelande", "surcoat_sideless", "girdle",
                                  # 2026-12-10: every shop-only fancy piece
                                  "pigeon_pourpoint", "trained_gown", "dagged_houppelande",
                                  "robe_of_estate", "cap_of_estate", "jewelled_crespine")},
    # the Jeweler keeps a weekly shelf of ready pieces (the jeweller, 2026-11-12): rolled by
    # clothes_shop._roll_jewel_shelf within the city's wealth (its metals and stones are capped
    # by `wealth_mult`), on blob["clothes"] like every other shelf. No showpieces.
    "Jeweler": {"n": 6, "stations": ("noble",), "trim": True, "jewel": True, "showpieces": 0,
                "pool": ("plain_ring", "signet_ring", "arm_ring", "bracelet", "ring_brooch",
                         "dress_pin", "chain", "pendant", "pendant_cross", "circlet")},
}
SHOWPIECE_FABRIC = "cloth-of-gold"   # tier 4 (outfit_catalogue.FABRICS)


def till_seed(subcat, settlement_type, wealth_mult=1.0):
    table = TILL_SEED_MARKET if subcat == "Market" else TILL_SEED
    base = table.get(settlement_type or "Town", table["Town"])
    return max(24, int(round(base * float(wealth_mult or 1.0))))


def price_quarter_key(d):
    """Prices shift four times a year — enough that WHERE you sell matters,
    without a supply/demand sim."""
    return f"{d.year:04d}Q{(d.month - 1) // 3}"


def _h01(key):
    import zlib
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def local_factor(county_id, cls, quarter_key, wealth_mult=1.0):
    """Deterministic local price wobble, biased by county wealth: rich
    counties import luxuries cheaper and pay dearer for food."""
    loc = 0.90 + 0.25 * _h01(f"px|{county_id}|{cls}|{quarter_key}")
    w = float(wealth_mult or 1.0)
    if cls in (CLS_LUXURY, CLS_ARMS):
        loc *= 1.0 - 0.05 * (w - 1.0)
    elif cls == CLS_FOOD:
        loc *= 1.0 + 0.05 * (w - 1.0)
    return max(0.75, min(1.35, loc))


def list_price(good_key, county_id, quarter_key, wealth_mult=1.0,
               surcharge=1.0):
    base = good_price(good_key)
    cls = good_class(good_key)
    f = local_factor(county_id, cls, quarter_key, wealth_mult)
    return max(1, int(round(base * f * float(surcharge or 1.0))))


def sell_price(base_value, county_id, cls, quarter_key, wealth_mult=1.0):
    """What a counter offers for an item worth base_value pence."""
    f = local_factor(county_id, cls or CLS_WARES, quarter_key, wealth_mult)
    return max(1, int(round(int(base_value) * SELL_RATE * f)))


# ---------------------------------------------------------------------------
# Inn SERVICES (Living Inn epic, phase F) — what a taproom and its beds sell,
# kept apart from GOODS on purpose: a service is consumed on the spot (no
# ItemNode, no shelf stock) and GOODS keys are forever (worlds persist them).
# Same tuple shape as GOODS: (display name, base price in pence, class).
# Drinks and meals ride the FOOD class (rich counties pay dearer for food);
# rooms are CLS_LODGING, which local_factor gives no wealth bias at all, so a
# bed prices like wares. The grade of the house (a hovel, a good inn, a fine
# one) is NOT here: price_of takes it as grade_mult.
# ---------------------------------------------------------------------------

SERVICES = {
    "ale_cup": ("A cup of ale", 1, CLS_FOOD),
    "wine_cup": ("A cup of wine", 2, CLS_FOOD),
    "mead_cup": ("A cup of mead", 2, CLS_FOOD),
    "dram": ("A dram of strong drink", 3, CLS_FOOD),
    "pottage": ("A bowl of pottage", 1, CLS_FOOD),
    "roast": ("Roast meat", 4, CLS_FOOD),
    "supper": ("Supper", 2, CLS_FOOD),
    "bed_loft": ("A bed in the loft", 1, CLS_LODGING),
    "room_private": ("A private room", 3, CLS_LODGING),
    "room_best": ("The best room", 6, CLS_LODGING),
}

GENTRY_MULT = 1.5          # the house charges a lord's party more


def service_name(key):
    return SERVICES[key][0]


def service_price(key):
    """Base anchor price in pence (before local variation, grade, gentry)."""
    return SERVICES[key][1]


def service_class(key):
    return SERVICES[key][2]


def price_of(service_key, county_id, quarter_key, wealth_mult=1.0,
             grade_mult=1.0, gentry=False):
    """What an inn asks, in whole pence, for one service: the anchor price x
    the county's local factor (wobble + wealth bias) x the house's grade x
    the gentry surcharge. Pure and deterministic; never below 1d."""
    base = service_price(service_key)
    f = local_factor(county_id, service_class(service_key), quarter_key,
                     wealth_mult)
    g = 1.0 if grade_mult is None else float(grade_mult)
    raw = base * f * g * (GENTRY_MULT if gentry else 1.0)
    return max(1, int(round(raw)))


TRADE_FROZEN_REASON = "The shutters are barred while the siege holds."


def _place_ancestry(conn, place_id):
    """Walk CONTAINS upward from `place_id` (Kuzu Law #3) -> (seen_ids, county_id, fort_id)."""
    import json
    seen, cty, fort, cur = set(), None, None, str(place_id)
    for _ in range(8):
        if not cur or cur in seen:
            break
        seen.add(cur)
        res = conn.execute("MATCH (n:LocationNode {id: $id}) OPTIONAL MATCH (p:LocationNode)-[:CONTAINS]->(n) "
                           "RETURN n.type, p.id, n.blob ORDER BY p.id LIMIT 1", {"id": cur})
        row = res.get_next() if res.has_next() else None
        if not row:
            break
        ntype, p_up, raw_b = row
        cty, fort = cty or (cur if ntype == "County" else None), fort or (cur if ntype == "Fortification" else None)
        ps = (json.loads(raw_b) or {}).get("parent_settlement_id") if (not p_up and ntype == "Structure" and raw_b and raw_b.startswith("{")) else None
        cur = str(p_up or ps or "")
    if not cty:
        try:
            from db import rider_fog
            cty = rider_fog._county_of_place(conn, place_id)
        except Exception:
            pass
    return seen, cty, fort


def trade_frozen(conn, settlement_id):
    """Return a concise prose reason when `settlement_id` lies under an active siege, else None."""
    if conn is None or not settlement_id:
        return None
    import json, sys
    cut, forts, sgs = set(), set(), []
    try:
        from db import econ
        st = econ.load(conn)
        cut, forts = set(st.get("siege_cut") or ()), set(st.get("siege_forts") or ())
    except Exception:
        pass
    try:
        res = conn.execute("MATCH (w:WarNode) WHERE w.status = 'raging' RETURN w.id, w.goal_title, w.detail ORDER BY w.id")
        while res.has_next():
            wid, gt, raw_d = res.get_next()
            sg = (json.loads(raw_d) if raw_d else {}).get("siege") or {}
            if sg.get("invest_day") and not sg.get("fallen_day"):
                sgs.append((wid, gt, sg))
    except Exception:
        pass
    if not (cut or forts or sgs):
        wl = sys.modules.get("db.war_leaguer")
        return TRADE_FROZEN_REASON if (wl and getattr(getattr(wl, "place_locked", None), "__module__", "") != "db.war_leaguer" and wl.place_locked(conn, settlement_id)) else None
    try:
        seen, cty, fort = _place_ancestry(conn, settlement_id)
    except Exception:
        seen, cty, fort = {str(settlement_id)}, None, None
    if (cty and cty in cut) or (fort and fort in forts) or (seen & (cut | forts)):
        return TRADE_FROZEN_REASON
    if sgs:
        try:
            from db import war_leaguer as wl
            for wid, gt, sg in sgs:
                w = {"id": wid, "goal_title": gt}
                if (sg.get("target_loc") in seen or sg.get("town_loc") in seen
                        or (fort and wl.siege_fort(conn, sg, w) == fort) or (cty and wl._siege_county(conn, w, sg) == cty)):
                    return TRADE_FROZEN_REASON
            if wl.place_locked(conn, settlement_id):
                return TRADE_FROZEN_REASON
        except Exception:
            pass
    return None


# Haggle day-factors by challenge band (finances M2): the SERVER moves the
# numbers; the LLM only performs the concession or the refusal.
HAGGLE_FACTORS = {
    "success": {"buy": 0.85, "sell": 1.10},
    "partial_success": {"buy": 0.93, "sell": 1.05},
    "partial_failure": {"buy": 1.0, "sell": 1.0},
    "full_failure": {"buy": 1.05, "sell": 0.95},
}


# ---------------------------------------------------------------------------
# Bulk commodity want multipliers & produce derivation (finances II, D5)
# ---------------------------------------------------------------------------

WANT_MULT = 1.4
UNWANTED_MULT = 0.8


def produce_of(county_blob: dict, has_mine_works: bool = False) -> list[str]:
    """Derive what a county produces from durable blob flags:
    has_plains -> "grain_sack";
    on_hills or has_mountain -> "wool_sack";
    has_sea or has_river -> "fish_barrel";
    has_forest -> "timber_load";
    has_sea -> "salt_sack";
    has_mine_works -> "ore_load".

    Read flags with .get(..., False); return a sorted list without duplicates.
    Accepts either a county or a settlement blob dict (the settlement-level
    flags has_forest/has_plains/on_hills live on settlement blobs today; the
    caller merges).
    """
    b = county_blob or {}
    produced = set()
    if b.get("has_plains", False):
        produced.add("grain_sack")
    if b.get("on_hills", False) or b.get("has_mountain", False):
        produced.add("wool_sack")
    if b.get("has_sea", False) or b.get("has_river", False):
        produced.add("fish_barrel")
    if b.get("has_forest", False):
        produced.add("timber_load")
    if b.get("has_sea", False):
        produced.add("salt_sack")
    if has_mine_works or b.get("has_mine_works", False):
        produced.add("ore_load")
    return sorted(produced)


def want_mult(good_key: str, local_produce: list[str]) -> float:
    """WANT_MULT if the good is bulk and not in local_produce,
    UNWANTED_MULT if bulk and in local_produce, 1.0 for non-bulk.
    """
    if good_key in GOODS and good_class(good_key) == CLS_BULK:
        if local_produce and good_key in local_produce:
            return UNWANTED_MULT
        return WANT_MULT
    return 1.0

