"""Commodities catalog (db/econ_catalog.py) — pure data and pure functions.

No Kuzu connection, no I/O. Holds the 16 Wave 1 commodities (GOODS), the food
consumption order (EAT_ORDER), the 13 industry kinds and their recipes and
OCCUPATIONS bindings (INDUSTRIES), deterministic settlement/landmark/mine
industry seeding (seed_industries), and pure demand/target/price/band math.
"""
import datetime
import math
import zlib

from db import finance_model as fm

CLS_RAW = "raw"
CLS_PROCESSED = "processed"
CLS_FINISHED = "finished"
CLS_LUXURY = "luxury"

# key: (name, base pence/unit, food person-days/unit, weekly rot fraction, class)
# The six existing bulk keys keep their ids and prices.
GOODS = {
    # Stored grain rots ~0.4% a week (~19% a year); a granary halves it (scarcity v2.1).
    "grain_sack": ("grain", 8, 25, 0.004, CLS_RAW),
    "fresh_fish_load": ("fresh fish", 6, 15, 0.5, CLS_RAW),
    "salt_sack": ("salt", 30, 0, 0.0, CLS_RAW),
    "wool_sack": ("wool", 24, 0, 0.0, CLS_RAW),
    "timber_load": ("timber", 6, 0, 0.0, CLS_RAW),
    "stone_load": ("stone", 12, 0, 0.0, CLS_RAW),
    "ore_load": ("iron ore", 40, 0, 0.0, CLS_RAW),
    "flour_sack": ("flour", 10, 30, 0.02, CLS_PROCESSED),
    # Ale was a staple of the medieval diet: a cask keeps most of its grain's
    # food (20 of 25) so brewing does not starve the county (tuned 10-23).
    "ale_cask": ("ale", 8, 20, 0.05, CLS_PROCESSED),
    "fish_barrel": ("salt fish", 18, 30, 0.0, CLS_PROCESSED),
    "charcoal_load": ("charcoal", 8, 0, 0.0, CLS_PROCESSED),
    "iron_bar": ("iron", 48, 0, 0.0, CLS_PROCESSED),
    "cloth_bolt": ("cloth", 36, 0, 0.0, CLS_PROCESSED),
    "bread_batch": ("bread", 12, 36, 0.15, CLS_FINISHED),
    "tools_crate": ("tools", 64, 0, 0.0, CLS_FINISHED),
    "arms_crate": ("arms", 96, 0, 0.0, CLS_FINISHED),
    "wine_cask": ("wine", 60, 0, 0.0, CLS_LUXURY),
    "furs_bale": ("furs", 120, 0, 0.0, CLS_LUXURY),
    "spice_box": ("spices", 200, 0, 0.0, CLS_LUXURY),
}

# Food is eaten in this order (perishable and baked/brewed first, grain last).
EAT_ORDER = (
    "fresh_fish_load",
    "bread_batch",
    "ale_cask",
    "flour_sack",
    "fish_barrel",
    "grain_sack",
)

FOOD_GOODS = EAT_ORDER

# The six bulk keys from trade_catalog.CLS_BULK that the doctor folds if found
# on legacy shop shelves.
LEGACY_BULK_GOODS = (
    "grain_sack",
    "wool_sack",
    "fish_barrel",
    "timber_load",
    "salt_sack",
    "ore_load",
)

BAND_PLENTY = "plenty"
BAND_ENOUGH = "enough"
BAND_LEAN = "lean"
BAND_DEARTH = "dearth"
BAND_FAMINE = "famine"
FOOD_BANDS = (BAND_PLENTY, BAND_ENOUGH, BAND_LEAN, BAND_DEARTH, BAND_FAMINE)

# Weekly non-food consumer demand per 100 people (and arms per 100 of arms pool).
# Scarcity tuning 4 (10-25 s5 sim: on an untapped map these rates - set for a fully built world -
# kept every county's staples unmet for good): peasants spin and mend their own; salt and cloth
# 0.5 -> 0.3, tools 0.15 -> 0.1 (tuning 1 had already halved it from 0.3).
NONFOOD_DEMAND_PER_100 = {
    "tools_crate": 0.1,
    "cloth_bolt": 0.3,
    "timber_load": 1.0,
    "salt_sack": 0.3,
}
ARMS_DEMAND_PER_100 = 0.2

# Final consumers so no good is produce-only (scarcity v2.2). Rates are per 100 people a
# week unless said; they sit beside NONFOOD_DEMAND_PER_100 so a county's ordinary demand
# shows in its target and price.
HOUSEHOLD_WOOL_PER_100 = 0.3     # home spinning - only where the county has no weaver
HOUSEHOLD_CHARCOAL_PER_100 = 0.5  # winter heat, in the WINTER_MONTHS only
WINTER_MONTHS = (11, 12, 1, 2, 3)
HOUSEHOLD_IRON_PER_100 = 0.1     # nails and mending
WORK_UPKEEP_STONE = 0.5          # per built work a week, paid in kind (county blob works.built)
WORK_UPKEEP_TIMBER = 0.5         # ... on top of the households' timber

# The four household staples whose supply moves the folk's unrest (scarcity v2.2f).
STAPLE_GOODS = ("timber_load", "salt_sack", "cloth_bolt", "tools_crate")
STAPLE_MET_FRACTION = 0.5        # a staple is "met" in a week when >= half its demand was supplied
STAPLE_WINDOW_WEEKS = 4          # ... and for the month when met in at least half of the last 4 weeks
# Monthly unrest delta by staples met. Softened from {4, 2, 0, -3, -6} (5-year sim, 10-25, untapped world):
# staples were met 0-1 of 4 in nearly every county because tools, salt and cloth need works not yet built,
# and +4/+2 drove median unrest to 52 and the top tenth to 84 by year 2 - riots for a thing the county
# cannot yet build.
GOODS_MET_UNREST = {0: 1, 1: 0, 2: 0, 3: -1, 4: -2}   # tuning 4 (was +2/+1 at 0/1): going without is the
                                                     # ordinary state of an untapped county, not a grievance
GOODS_MET_GRACE_DAYS = 90        # no staple unrest in a county's first 90 days of economy

# Bootstrap pile in every county store, once, so the first camp can be built (scarcity v2.2d).
BOOTSTRAP_PILE = {"timber_load": 25, "stone_load": 15}

# Production ceiling: an industry stops making a good at max(1.5 x the county's target, 30
# units) + the works' own wants (scarcity v2.2a). 1.5x lifts stock above SURPLUS_MULT so
# trains still export the glut.
PROD_CEILING_MULT = 1.5
PROD_CEILING_MIN = 30.0
SURPLUS_MULT = 1.2               # stock above this x target is a surplus (was 1.5; scarcity v2.2, F03)

# Price clamp (scarcity v2.2e) and the shop counter's cap on it (F11).
PRICE_MULT_MIN = 0.25
PRICE_MULT_MAX = 4.0
SHOP_PRICE_MULT_CAP = 2.5

# Grain stores (scarcity v2.1): the whole year's harvest lands in September, so the cap
# above which stock rots fast is high - 11 months of the county's need (18 with a granary).
STORE_CAP_MONTHS = 11.0
STORE_CAP_MONTHS_GRANARY = 18.0
OVERFLOW_ROT = 0.05              # weekly rot of grain above the cap
SEED_SHARE = 0.15                # share of the harvest set aside as seed corn
SEED_FLOOR = 0.6                 # next harvest x (0.6 + 0.4 x seed kept / wanted): gentle, no spiral

# Weekly luxury demand per 100 people, Towns/Cities only (county people_total >= 600).
LUXURY_GOODS = (
    "wine_cask",
    "furs_bale",
    "spice_box",
)
LUXURY_MIN_PEOPLE = 600
LUXURY_DEMAND_PER_100 = {
    "wine_cask": 0.2,
    "furs_bale": 0.05,
    "spice_box": 0.03,
}

# Wants and prosperity (scarcity v2.5, P3). Three tiers of want per county; the NEEDS tier is the
# four staples above (goods_met). Every effect of a met want is a boon - an unmet want costs
# nothing but the boon, so a want no road can meet (fish in the hills) never hurts.
COMFORT_GOODS = ("ale_cask", "bread_batch", "fish_barrel")   # the comforts tier: ale, bread, salt fish
# PROSPEROUS COMMONS BUY MORE (scarcity v2.19 item 5): what the county's folk hold above their
# reserve (people x econ.FOLK_D_PER_HEAD) raises their household, comfort and luxury demand by
# 1 + FOLK_SPARE_DEMAND x ln(1 + spare a head / FOLK_D_PER_HEAD) - smooth, and never stopping
# (a richer county always wants a little more), but slowly: twice the reserve a head is about
# x1.35, twenty-five times it about x2.6. Below the reserve the luxuries are not wanted at all.
FOLK_SPARE_DEMAND = 0.5
COMFORTS_MET_MIN = 2             # the tier counts as met when this many of the three are (each in 2 of the last 4 weeks)
NAMED_WANT_MULT = 3.0            # a named luxury want triples that county's demand (and so its target and price)
LUX_WANT_TWO_P = 0.40            # share of towns that crave two luxuries rather than one
LUX_WANT_TWO_P_CITY = 0.70       # ... of county people >= LUX_WANT_CITY_PEOPLE (a city)
LUX_WANT_CITY_PEOPLE = 1500
LUX_WANT_DRIFT_P = 0.25          # each named want changes in a given year at 1 in 4 (keyed on county + year)
LUX_WANT_KEEP_PEOPLE = 480       # a county that falls under this many souls loses its wants (hysteresis under 600)
WANTS_UNREST_MIN = -4            # the staples, comforts and named wants TOGETHER move a county's monthly unrest
WANTS_UNREST_MAX = 3             # by no more than this (one clamp, econ_step.month_people; the food band is separate)
WANT_UNREST_COMFORTS = -1        # monthly unrest while the comforts are met
WANT_UNREST_NAMED = -2           # ... while any named want is met
WANT_GROWTH_COMFORTS = 0.5       # extra growth while the comforts are met: this x the band's monthly step
RENDER_MOD_NAMED = 0.05          # render +5% while a named want is met (a content town)
RENDER_MOD_ALL = 0.10            # +10% while every want (needs, comforts, all named) is met
RENDER_MOD_MAX = 0.10            # the total render modifier is clamped to +/- this
# The court eats (scarcity v2.5): units a boarded head draws from the seat county's store each month.
# Lean = nothing. A short luxury is bought in at COURT_LUX_BUY_MULT x its base price, or the lordly
# table's renown gain is forfeit. Winter furs only in WINTER_MONTHS.
COURT_TABLE_PER_HEAD = {
    "customary": {"ale_cask": 0.30, "cloth_bolt": 0.08},
    "lordly": {"ale_cask": 0.30, "cloth_bolt": 0.08,
               "wine_cask": 0.05, "spice_box": 0.006, "furs_bale": 0.01},
}
COURT_LUX_BUY_MULT = 1.5
COURT_STORE_SHARE = 0.5          # the court never strips more than this share of a good from the county's store

ASSIZE_BAKERY_MULT = 0.5
GRANARY_ROT_MULT = 0.5

LOT_UNITS = 10
CART_LOTS = 2
COG_LOTS = 30
MERCHANT_COG_LOTS_MIN = 30
MERCHANT_COG_LOTS_MAX = 50

# Share of weekly food need (person-days) used to size each food good's 8-week target.
FOOD_SHARES = {
    "grain_sack": 0.55,
    "bread_batch": 0.15,
    "flour_sack": 0.10,
    "ale_cask": 0.08,
    "fish_barrel": 0.07,
    "fresh_fish_load": 0.05,
}

WEEKLY_NEED_PER_PERSON = 3.5      # half-board: 0.5 person-days per soul per day
# 14 sacks x 25 pd x 60% on the fields = ~210 pd a soul against a need of
# 0.5 x 365 = 182: an average harvest feeds the county with a little over, a
# bad one (~1 year in 7, harvest <= 0.78) runs short before the next (10-23).
HARVEST_SACKS_PER_WORKER = 20.0   # scarcity tuning 1 (10-25 s1 sim, was 14): seed 15% + rot ~8% ate a
                                  # margin that was ~0 - 43/99 counties in famine before the 2nd harvest;
                                  # 20 runs a normal year ~25% over need, rot and the store cap take the rest
HARVEST_TOOLS_DIVISOR = 20.0
HARVEST_TOOLS_MULT = 1.10
HOLDING_STRETCH = 1.5             # max holdings worked per field hand when arable > hands (F3, sim-tuned)
STRETCH_YIELD = 0.5               # yield on extra vacant arable worked up to HOLDING_STRETCH (F3, sim-tuned)

# INDUSTRIES — ordered raw -> processed -> finished so a single weekly pass
# mills before baking, fishes/salts before curing, fells before burning, and
# smelts before forging.
# Each entry:
#   faces:        tuple of placeholder_generator.OCCUPATIONS subcategories
#   master_role:  primary master role string
#   master_roles: tuple of all valid master roles across its faces
#   roles:        alias for master_roles
#   cap:          weekly capacity per level at a full 6-day crew
#   sea_cap:      weekly capacity per level when at sea (fishery: 40 vs 25)
#   recipes:      tuple of (inputs_dict, outputs_dict) per unit of capacity
INDUSTRIES = {
    "mill": {
        "kind": "mill",
        "name": "Mill",
        "faces": ("Watermill", "Windmill"),
        "master_role": "Miller",
        "master_roles": ("Miller",),
        "roles": ("Miller",),
        "cap": 120,
        "sea_cap": 120,
        "recipes": (({"grain_sack": 1.0}, {"flour_sack": 1.0}),),
    },
    "bakery": {
        "kind": "bakery",
        "name": "Bakery",
        "faces": ("Bakery",),
        "master_role": "Baker",
        "master_roles": ("Baker",),
        "roles": ("Baker",),
        "cap": 80,
        "sea_cap": 80,
        "recipes": (({"flour_sack": 1.0}, {"bread_batch": 1.0}),),
    },
    "brewery": {
        "kind": "brewery",
        "name": "Brewery",
        "faces": ("Brewery", "Tavern"),
        "master_role": "Brewer",
        "master_roles": ("Brewer", "Tavern Keeper"),
        "roles": ("Brewer", "Tavern Keeper"),
        "cap": 30,
        "sea_cap": 30,
        "recipes": (({"grain_sack": 1.0}, {"ale_cask": 1.0}),),
    },
    "fishery": {
        "kind": "fishery",
        "name": "Fishery",
        "faces": ("Fisherman's Hut", "Fishing Pier", "Fishing Shack"),
        "master_role": "Fisherman",
        "master_roles": ("Fisherman",),
        "roles": ("Fisherman",),
        "cap": 25,
        "sea_cap": 40,
        "recipes": (({}, {"fresh_fish_load": 1.0}),),
    },
    "saltern": {
        "kind": "saltern",
        "name": "Saltern",
        "faces": ("Salt Pan", "Salt Pans"),
        "master_role": "Salter",
        "master_roles": ("Salter",),
        "roles": ("Salter",),
        "cap": 20,
        "sea_cap": 20,
        "recipes": (({}, {"salt_sack": 1.0}),),
    },
    "salter": {
        "kind": "salter",
        "name": "Salter",
        "faces": ("Fish Market",),
        "master_role": "Fishmonger",
        "master_roles": ("Fishmonger",),
        "roles": ("Fishmonger",),
        "cap": 20,
        "sea_cap": 20,
        "recipes": (({"fresh_fish_load": 2.0, "salt_sack": 0.5}, {"fish_barrel": 1.0}),),
    },
    "woodcutter": {
        "kind": "woodcutter",
        "name": "Woodcutter",
        "faces": ("Woodcutter's Cabin", "Logging Camp"),
        "master_role": "Woodcutter",
        "master_roles": ("Woodcutter",),
        "roles": ("Woodcutter",),
        "cap": 30,
        "sea_cap": 30,
        "recipes": (({}, {"timber_load": 1.0}),),
    },
    "kiln": {
        "kind": "kiln",
        "name": "Charcoal Kiln",
        "faces": ("Charcoal Kiln", "Charcoal Burner's Kiln"),
        "master_role": "Charcoal Burner",
        "master_roles": ("Charcoal Burner",),
        "roles": ("Charcoal Burner",),
        "cap": 20,
        "sea_cap": 20,
        "recipes": (({"timber_load": 1.0}, {"charcoal_load": 1.0}),),
    },
    "quarry": {
        "kind": "quarry",
        "name": "Quarry",
        "faces": ("Quarry", "Stonecutter", "Masonry"),
        "master_role": "Quarryman",
        "master_roles": ("Quarryman", "Stonecutter", "Mason"),
        "roles": ("Quarryman", "Stonecutter", "Mason"),
        "cap": 20,
        "sea_cap": 20,
        "recipes": (({}, {"stone_load": 1.0}),),
    },
    "shepherds": {
        "kind": "shepherds",
        "name": "Shepherds",
        "faces": ("Shepherd's Hut", "Grazing Pasture"),
        "master_role": "Shepherd",
        "master_roles": ("Shepherd", "Herdsman"),
        "roles": ("Shepherd", "Herdsman"),
        "cap": 15,
        "sea_cap": 15,
        "recipes": (({}, {"wool_sack": 1.0}),),
    },
    # The two domestic luxuries (scarcity v2.5, P3): geography decides who has them. Both seed at
    # level 0 (a potential) and are raised by the ordinary ind:<kind> works.
    "hunting_lodge": {
        "kind": "hunting_lodge",
        "name": "Hunting Lodge",
        "faces": ("Hunter's Cabin",),
        "master_role": "Hunter",
        "master_roles": ("Hunter",),
        "roles": ("Hunter",),
        "cap": 6,          # furs a week a level (a bale is 120d; a city wants ~2 a week)
        "sea_cap": 6,
        "recipes": (({}, {"furs_bale": 1.0}),),
    },
    "vineyard": {
        "kind": "vineyard",
        "name": "Vineyard",
        "faces": ("Vineyard",),
        "master_role": "Vintner",
        "master_roles": ("Vintner",),
        "roles": ("Vintner",),
        "cap": 12,         # wine casks a week a level (a cask is 60d; a city wants ~3 a week, 9 craving it)
        "sea_cap": 12,
        "recipes": (({}, {"wine_cask": 1.0}),),
    },
    "mine": {
        "kind": "mine",
        "name": "Iron Mine",
        "faces": ("Mine",),
        "master_role": "Mine Foreman",
        "master_roles": ("Mine Foreman",),
        "roles": ("Mine Foreman",),
        "cap": 15,
        "sea_cap": 15,
        "recipes": (({}, {"ore_load": 1.0}),),
    },
    "smith": {
        "kind": "smith",
        "name": "Smithy",
        "faces": ("Blacksmith", "Smithy"),
        "master_role": "Blacksmith",
        "master_roles": ("Blacksmith",),
        "roles": ("Blacksmith",),
        "cap": 10,
        "sea_cap": 10,
        "recipes": (
            ({"ore_load": 1.0, "charcoal_load": 1.0}, {"iron_bar": 1.0}),
            # tuning 3: a smith with no charcoal smelts over a wood fire, at twice the fuel
            ({"ore_load": 1.0, "timber_load": 2.0}, {"iron_bar": 1.0}),
            ({"iron_bar": 1.0, "timber_load": 1.0}, {"tools_crate": 1.0}),
            ({"iron_bar": 1.0, "charcoal_load": 1.0}, {"arms_crate": 1.0}),
        ),
    },
    "weaver": {
        "kind": "weaver",
        "name": "Weaver",
        "faces": ("Weaver",),
        "master_role": "Weaver",
        "master_roles": ("Weaver",),
        "roles": ("Weaver",),
        "cap": 10,
        "sea_cap": 10,
        "recipes": (({"wool_sack": 1.0}, {"cloth_bolt": 1.0}),),
    },
}

# Face subcategory -> industry kind
FACE_TO_KIND = {
    face: kind
    for kind, spec in INDUSTRIES.items()
    for face in spec["faces"]
}

_FACES_LONGEST_FIRST = tuple(
    sorted(FACE_TO_KIND.keys(), key=lambda s: (-len(s), s))
)


def h01(key: str) -> float:
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def good_name(key: str) -> str:
    return GOODS[key][0]


def good_base_d(key: str) -> int:
    return int(GOODS[key][1])


def good_food_pd(key: str) -> int:
    return int(GOODS[key][2])


def good_rot(key: str) -> float:
    return float(GOODS[key][3])


def good_class(key: str) -> str:
    return GOODS[key][4]


def is_food(key: str) -> bool:
    return key in GOODS and GOODS[key][2] > 0


def is_luxury(key: str) -> bool:
    return key in GOODS and GOODS[key][4] == CLS_LUXURY


def industry_cap(kind: str, has_sea: bool = False) -> int:
    spec = INDUSTRIES[kind]
    return int(spec["sea_cap"] if has_sea else spec["cap"])


def kind_for_face(face_or_name: str, blob: dict = None, include_mine: bool = False):
    """Resolve an industry kind from a structure's blob/subcategory or name."""
    b = blob if isinstance(blob, dict) else {}
    if b.get("unpeopled") or b.get("wild_scene"):
        return None
    stored = False
    for key in ("kind", "charter_subcategory"):
        val = b.get(key)
        if val:
            stored = True
            k = FACE_TO_KIND.get(val)
            if k and (include_mine or k != "mine"):
                return k
    if stored:
        return None
    text = str(face_or_name or "").strip()
    if not text:
        return None
    if text in FACE_TO_KIND:
        k = FACE_TO_KIND[text]
        return k if (include_mine or k != "mine") else None
    low = text.lower()
    for face in _FACES_LONGEST_FIRST:
        k = FACE_TO_KIND[face]
        if not include_mine and k == "mine":
            continue
        if face.lower() in low:
            return k
    return None


def is_iron_mine(mine_entry) -> bool:
    """True when a Mine POI node/dict/string is an Iron Mine (blob.ore first,
    then finance_works' name fallback for old worlds)."""
    if isinstance(mine_entry, str):
        return "iron" in mine_entry.lower()
    if not isinstance(mine_entry, dict):
        return False
    blob = mine_entry.get("blob") if isinstance(mine_entry.get("blob"), dict) else {}
    ore = mine_entry.get("ore") or blob.get("ore")
    if ore:
        return str(ore).strip().lower() == "iron"
    name = str(mine_entry.get("name") or "").lower()
    return "iron" in name


# The five ores a Mine node can hold and the richness poi_generator rolls for each (its
# mine_types table); a node without the recorded value reads it from its ore (scarcity v2.4).
ORE_RICHNESS = {"iron": 0.1, "copper": 0.1, "silver": 0.2, "gold": 0.4, "gemstone": 0.5}
# Ores that only add coin to the render (the mine makes 1 ore_load a level a week; the pence come
# from finance_works.render_adders) rather than feeding the smith (scarcity v2.4, F06).
COIN_ORES = ("silver", "gold", "gemstone")


def mine_ore_of(mine_entry):
    """The ore ('iron'|'copper'|'silver'|'gold'|'gemstone') of a Mine POI node/dict/string
    (blob.ore first, then the '<Ore> Mine' in its name for old worlds), or None."""
    if isinstance(mine_entry, str):
        name, ore = mine_entry, ""
    elif isinstance(mine_entry, dict):
        blob = mine_entry.get("blob") if isinstance(mine_entry.get("blob"), dict) else {}
        ore = mine_entry.get("ore") or blob.get("ore") or ""
        name = str(mine_entry.get("name") or "")
    else:
        return None
    ore = str(ore).strip().lower()
    if ore:
        return ore if ore in ORE_RICHNESS else None
    low = f" {name.lower()} "
    for cand in sorted(ORE_RICHNESS):
        if f" {cand} mine" in low:
            return cand
    return "iron" if "iron" in low else None


def mine_richness_of_entry(mine_entry) -> float:
    """The recorded richness (0.1-0.5) of a Mine entry, else its ore's table value."""
    if isinstance(mine_entry, dict):
        blob = mine_entry.get("blob") if isinstance(mine_entry.get("blob"), dict) else {}
        val = mine_entry.get("richness", blob.get("richness"))
        if val is not None:
            try:
                return round(float(val), 2)
            except (TypeError, ValueError):
                pass
    return float(ORE_RICHNESS.get(mine_ore_of(mine_entry) or "iron", 0.1))


# Bog iron and hill veins (scarcity tuning 1): the share of river counties without iron or copper
# holding bog ore, its richness and yield (half a mine's), and the share of hill/mountain counties
# without it holding a vein.
BOG_IRON_P = 0.7
BOG_IRON_RICHNESS = 0.05
BOG_IRON_YIELD = 0.5
HILL_ORE_P = 0.35
HILL_ORE_RICHNESS = 0.1


def mine_yield_mult(row) -> float:
    """Multiplier on a mine row's weekly capacity (scarcity v2.4, F06): iron and copper make
    ore_load x (1 + richness); silver, gold and gemstone make 1 ore_load a level a week (their
    value is coin in the render). A legacy row with no ore is plain iron, x1.0."""
    row = row if isinstance(row, dict) else {}
    ore = str(row.get("ore") or "iron")
    if ore in COIN_ORES:
        return 1.0 / float(INDUSTRIES["mine"]["cap"])
    if row.get("bog"):
        return BOG_IRON_YIELD
    try:
        rich = float(row.get("richness") or 0.0)
    except (TypeError, ValueError):
        rich = 0.0
    return 1.0 + max(0.0, rich)


def _landmark_kind(lm):
    if isinstance(lm, str):
        if lm in INDUSTRIES and lm != "mine":
            return lm
        return kind_for_face(lm, include_mine=False)
    if not isinstance(lm, dict):
        return None
    if str(lm.get("id") or "").endswith("_scene"):
        return None
    if lm.get("industry_kind") in INDUSTRIES and lm.get("industry_kind") != "mine":
        return lm["industry_kind"]
    blob = lm.get("blob") if isinstance(lm.get("blob"), dict) else None
    if blob is None:
        # Dict itself might be a blob or carry kind/charter_subcategory
        blob = {k: lm[k] for k in ("kind", "charter_subcategory", "unpeopled", "wild_scene") if k in lm}
    if blob.get("kind") in INDUSTRIES and blob.get("kind") != "mine":
        return blob["kind"]
    return kind_for_face(lm.get("name") or lm.get("kind") or "", blob=blob, include_mine=False)


def _settlement_rank(s: dict, county_flags: dict) -> str:
    sb = s.get("blob") if isinstance(s.get("blob"), dict) else {}
    raw_type = str(s.get("rank") or s.get("type") or sb.get("kind") or "Town")
    if raw_type == "Village" or raw_type.lower() == "village":
        return "Village"
    kind = sb.get("kind")
    if kind in ("City", "Town"):
        return kind
    if raw_type in ("City", "Town"):
        return raw_type
    # LocationNode.type == 'Settlement': City when county wealth_mult >= CITY_WEALTH_MULT_MIN
    mult = float(
        s.get("wealth_mult")
        or (county_flags or {}).get("wealth_mult")
        or 1.0
    )
    return "City" if mult >= fm.CITY_WEALTH_MULT_MIN else "Town"


def _settlement_flags(s: dict) -> dict:
    sb = s.get("blob") if isinstance(s.get("blob"), dict) else {}
    setting = sb.get("setting") if isinstance(sb.get("setting"), dict) else {}
    if "on_hills" in sb:
        on_hills = bool(sb.get("on_hills"))
    elif "on_hills" in s:
        on_hills = bool(s.get("on_hills"))
    else:
        on_hills = bool(setting.get("on_hills"))
    return {
        "has_river": bool(sb.get("has_river", s.get("has_river", False))),
        "has_sea": bool(sb.get("has_sea", s.get("has_sea", False))),
        "has_mountain": bool(sb.get("has_mountain", s.get("has_mountain", False))),
        "has_forest": bool(sb.get("has_forest", s.get("has_forest", False))),
        "has_plains": bool(sb.get("has_plains", s.get("has_plains", False))),
        "on_hills": on_hills,
    }


# A City's bakery and smith start built at this level; every other potential starts at 0 (scarcity v2.4).
CITY_BUILT_LEVEL = 1
# The terrain-native trade, in the order the land decides it (scarcity v2.4): a county starts with
# the first of these it has a potential row for at level 1; everything else is unbuilt. The mill is
# not in the list: every county's seat has one on day 1 as well (food basics), so the native trade
# is a second, signature one - or none, on land that fits none of these.
NATIVE_ORDER = ("fishery", "woodcutter", "shepherds")
# Scarcity tuning 2 (10-25 s3 sim: after two years the untapped world held NO salt, cloth, tools,
# iron or charcoal anywhere - every county's staples unmet, unrest rising everywhere): the county
# seat keeps a few of its crafts working, chosen from the rows it would have had, staples first.
SEAT_KEEP_CRAFTS = {"Town": 2, "City": 4}
SEAT_CRAFT_ORDER = ("smith", "saltern", "weaver", "brewery", "bakery", "kiln", "salter")
# (tuning 3: a coastal seat keeps its saltern ahead of a weaver - the s4 sim held no salt at all)


# The vineyard needs warm southern land (scarcity v2.5): the southern part of the map (weather's
# north_frac, 0 = the southern edge) on low ground (weather's elevation), and most such counties
# have the slope for it. Both numbers are weather.climate_table's; the caller passes the verdict.
VINE_NORTH_FRAC_MAX = 0.40
VINE_ELEVATION_MAX = 0.35
VINE_P = 0.80


def vine_land(climate_row, county_id: str) -> bool:
    """True when a county (a weather.climate_table row: north_frac, elevation) is warm southern
    low land and its keyed roll `vine|<county>` clears VINE_P."""
    if not isinstance(climate_row, dict):
        return False
    if float(climate_row.get("north_frac", 1.0)) > VINE_NORTH_FRAC_MAX:
        return False
    if float(climate_row.get("elevation", 1.0)) > VINE_ELEVATION_MAX:
        return False
    return h01(f"vine|{county_id}") < VINE_P


_SEAT_RANK_NAME = {0: "Village", 1: "Town", 2: "City"}


def seed_industries(county_id: str, settlements, county_flags=None, mines=(), landmarks=(),
                    warm_land: bool = False, conn=None) -> list:
    """Deterministically seed a county's industries from its settlements'
    durable flags and rank, plus its existing wilderness landmarks and Mines.
    Pure function.

    Scarcity v2.4 (F05, F06): every potential row is seeded at level 0 (idle
    structure, not a ruin; economy views hide it until built) EXCEPT the county's
    one terrain-native level-1 trade (NATIVE_ORDER), a mill at the county seat and a
    City's bakery and smith.
    A Mine of ANY ore seeds a level-0 `mine` row carrying "ore" and "richness".
    Scarcity v2.5: a forest county seeds one level-0 hunting lodge (furs), and `warm_land` (the
    caller's verdict from `vine_land`) one level-0 vineyard (wine)."""
    cflags = county_flags if isinstance(county_flags, dict) else {}
    raw = []
    lodge_sid = vine_sid = None      # the first forest settlement; the first sunny-slope one

    ordered_settlements = sorted(
        (s for s in (settlements or ()) if isinstance(s, dict)),
        key=lambda x: str(x.get("id") or x.get("settlement_id") or ""),
    )
    seat_sid, seat_rank = "", -1     # the county seat: the highest-ranked settlement, then the lowest id
    for s in ordered_settlements:
        sid = str(s.get("id") or s.get("settlement_id") or "")
        rank = _settlement_rank(s, cflags)
        rank_n = {"Village": 0, "Town": 1, "City": 2}.get(rank, 0)
        if rank_n > seat_rank:
            seat_sid, seat_rank = sid, rank_n
        fl = _settlement_flags(s)
        river = fl["has_river"]
        sea = fl["has_sea"]
        mountain = fl["has_mountain"]
        forest = fl["has_forest"]
        plains = fl["has_plains"]
        hills = fl["on_hills"]
        if forest and lodge_sid is None:
            lodge_sid = sid
        if warm_land and vine_sid is None and (plains or river or hills) and not mountain:
            vine_sid = sid

        if rank == "Village":
            if river or plains:
                raw.append(("mill", 0, sid))
            if river or sea:
                raw.append(("fishery", 0, sid))
            if sea:
                raw.append(("saltern", 0, sid))
            if forest:
                raw.append(("woodcutter", 0, sid))
            if forest and h01(f"ind|{sid}|kiln") < 0.6:
                raw.append(("kiln", 0, sid))
            if hills or mountain:
                raw.append(("shepherds", 0, sid))
        elif rank == "Town":
            if river or plains:
                raw.append(("mill", 0, sid))
            raw.append(("bakery", 0, sid))
            if h01(f"ind|{sid}|brewery") < 0.6:
                raw.append(("brewery", 0, sid))
            raw.append(("smith", 0, sid))
            if h01(f"ind|{sid}|weaver") < 0.6:
                raw.append(("weaver", 0, sid))
            if river or sea:
                raw.append(("fishery", 0, sid))
                raw.append(("salter", 0, sid))
            if mountain:
                raw.append(("quarry", 0, sid))
        else:  # City: its guild crafts stand, bakery and smith built on day 1
            if river or plains:
                raw.append(("mill", 0, sid))
            raw.append(("bakery", CITY_BUILT_LEVEL, sid))
            raw.append(("brewery", 0, sid))
            raw.append(("smith", CITY_BUILT_LEVEL, sid))
            raw.append(("weaver", 0, sid))
            if river or sea:
                raw.append(("fishery", 0, sid))
                raw.append(("salter", 0, sid))
            if mountain:
                raw.append(("quarry", 0, sid))

    # The two domestic luxuries, one potential each (scarcity v2.5); a Hunter's Cabin in the wild
    # adds no second lodge row.
    if lodge_sid is not None:
        raw.append(("hunting_lodge", 0, lodge_sid))
    if warm_land:
        raw.append(("vineyard", 0, vine_sid or ""))

    from db import sites
    raw = [(k, lvl, sid, "", False) for k, lvl, sid in raw]

    db_conn = conn if (conn is not None and callable(getattr(conn, "execute", None))) else None
    if db_conn is None:
        try:
            import world_manager
            live = world_manager.live_conn()
            if live is not None and callable(getattr(live, "execute", None)):
                db_conn = live
        except Exception:
            pass
    if db_conn is None:
        try:
            import tick_engine
            tconn = getattr(tick_engine, "_conn", None)
            if tconn is not None and callable(getattr(tconn, "execute", None)):
                db_conn = tconn
        except Exception:
            pass
    if db_conn is None:
        try:
            import sys as _sys
            for _depth in (1, 2):
                _fr = _sys._getframe(_depth)
                _fc = _fr.f_locals.get("conn") if _fr is not None else None
                if _fc is not None and callable(getattr(_fc, "execute", None)):
                    db_conn = _fc
                    break
        except Exception:
            pass

    county_in_db = sites.county_exists(db_conn, county_id) if db_conn is not None else False
    if county_in_db:
        eff_sites = sites.county_sites(db_conn, county_id)
    else:
        eff_sites = sites.sites_from_entries(landmarks, mines)

    if eff_sites:
        is_new_world = any(sites.has_forge_site_markers(s) for s in eff_sites)
    elif county_in_db:
        is_new_world = sites.world_has_forged_sites(db_conn)
    else:
        is_new_world = False

    # County sites: wilderness landmarks of a face kind (potentials, level 0).
    for lm in (landmarks or ()):
        if isinstance(lm, dict):
            lm_b = sites._parse_blob(lm.get("blob") if "blob" in lm else lm)
            lm_norm = {**lm, "blob": lm_b} if "blob" in lm else lm
            lm_site_id = str(lm.get("id") or "")
            lm_hidden = bool(lm_b.get("hidden_at_forge", False))
        else:
            lm_norm, lm_site_id, lm_hidden = lm, "", False
        k = _landmark_kind(lm_norm)
        if not is_new_world:
            lm_site_id, lm_hidden = "", False      # H4: an old world's rows stay as they were seeded
        if k == "hunting_lodge":
            # a forged world (H4): one lodge row per Hunter's Cabin, the first taking the place of the
            # forest settlement's untagged placeholder; an old world keeps its single lodge row
            prev = next((i for i, r in enumerate(raw) if r[0] == "hunting_lodge"
                         and (not is_new_world or not r[3])), None)
            if prev is not None:
                if is_new_world:
                    raw[prev] = ("hunting_lodge", 0, "", lm_site_id, lm_hidden)
                continue
        if k == "vineyard":
            prev = next((i for i, r in enumerate(raw) if r[0] == "vineyard"), None)
            if prev is not None:
                if is_new_world and lm_site_id and not raw[prev][3]:
                    raw[prev] = ("vineyard", 0, raw[prev][2], lm_site_id, lm_hidden)
                continue
        if k:
            # (PLAN_ESTATES E7b, orchestrator) an estate fort's own mill is a REAL, WORKED mill: level 1 like the
            # seat's mill, never a level-0 potential. Only a Watermill carrying `estate_of`; nothing else moves.
            raw.append((k, 1 if (k == "mill" and isinstance(lm, dict) and lm_b.get("estate_of")) else 0, "", lm_site_id, lm_hidden))

    # The county's signature trade: fishery if coast or river, else woodcutter if forest, else
    # shepherds if hills - the first non-hidden row it has (settlement rows come first).
    for kind in NATIVE_ORDER:
        hit = next((i for i, r in enumerate(raw) if r[0] == kind and not r[4]), None)
        if hit is not None:
            raw[hit] = (kind, max(1, int(raw[hit][1])), raw[hit][2], raw[hit][3], raw[hit][4])
            break
    # ... and a mill at the seat, whatever the land (food basics: grain is eaten whole, or milled
    # and baked into more food). Raise the seat's own mill row if it has one, else add it.
    if seat_sid:
        hit = next((i for i, r in enumerate(raw) if r[0] == "mill" and r[2] == seat_sid), None)
        if hit is not None:
            raw[hit] = ("mill", max(1, int(raw[hit][1])), seat_sid, raw[hit][3], raw[hit][4])
        else:
            raw.append(("mill", 1, seat_sid, "", False))
        # ... and its established crafts (tuning 2): SEAT_KEEP_CRAFTS of the seat's own craft rows,
        # staples first, each kind once
        keep = SEAT_KEEP_CRAFTS.get(_SEAT_RANK_NAME.get(seat_rank, ""), 0)
        kept = 0
        for kind in SEAT_CRAFT_ORDER:
            if kept >= keep:
                break
            hit = next((i for i, r in enumerate(raw) if r[0] == kind and r[2] == seat_sid), None)
            if hit is None:
                continue
            if int(raw[hit][1]) < 1:
                raw[hit] = (kind, 1, seat_sid, raw[hit][3], raw[hit][4])
            kept += 1

    works_rec = cflags.get("works") if isinstance(cflags.get("works"), dict) else {}
    built_works = (works_rec.get("built") or {}) if isinstance(works_rec.get("built"), dict) else {}
    raw_built_sites = works_rec.get("built_sites")
    built_site_ids = (
        {str(x).strip() for x in raw_built_sites if x and str(x).strip()}
        if isinstance(raw_built_sites, (list, tuple, set, frozenset))
        else set()
    )
    has_mine_works = bool(cflags.get("has_mine_works") or built_works.get("mine_works")
                          or built_works.get("ind:mine"))
    mine_lvl = 1 if has_mine_works else 0

    mine_rows = []
    for m in (mines or ()):
        if isinstance(m, dict):
            mb = sites._parse_blob(m.get("blob"))
            m_norm = {**m, "blob": mb}
            m_site_id = str(m.get("id") or "")
        else:
            mb, m_norm, m_site_id = {}, m, ""
        if mb.get("vein"):
            continue
        ore = mine_ore_of(m_norm)
        if ore:
            mine_rows.append((
                ore, mine_richness_of_entry(m_norm), False,
                m_site_id if is_new_world else "", bool(mb.get("hidden_at_forge", False)),
            ))


    # Scarcity tuning 1 + Package P1/P5a: in new worlds bog iron ("Iron Bog" landmark) and hill
    # veins (vein Mine of ore Iron) are real forged sites; every forged site gets a row carrying
    # its `site_id`, hidden sites stay at level 0 until found and worked, and only a visible bog
    # starts worked at level 1. Old worlds keep the legacy hash roll unchanged.
    # H4: in a forged world EVERY Iron Bog and vein Mine is its own site and seeds its own row,
    # whatever other mines the county has (a hidden copper mine never takes a visible bog's row)
    has_iron_or_copper = any(o in ("iron", "copper") for o, _r, _b, _sid, _hid in mine_rows)
    if is_new_world or not has_iron_or_copper:
        if is_new_world:
            for s in eff_sites:
                s_id = str(s.get("id") or "")
                s_hid = bool(s.get("hidden_at_forge") or s["blob"].get("hidden_at_forge"))
                if s["kind"] == "Iron Bog":
                    mine_rows.append(("iron", BOG_IRON_RICHNESS, "bog", s_id, s_hid))
                elif s["kind"] == "Mine" and s["blob"].get("vein"):
                    rich = s["blob"].get("richness", HILL_ORE_RICHNESS)
                    try:
                        rich = round(float(rich), 2)
                    except (TypeError, ValueError):
                        rich = HILL_ORE_RICHNESS
                    mine_rows.append(("iron", rich, "vein", s_id, s_hid))
        else:
            fls = [_settlement_flags(s) for s in ordered_settlements]
            if any(f["has_river"] for f in fls) and h01(f"bog_iron|{county_id}") < BOG_IRON_P:
                mine_rows.append(("iron", BOG_IRON_RICHNESS, "bog", "", False))
            elif (any(f["has_mountain"] or f["on_hills"] for f in fls)
                  and h01(f"hill_ore|{county_id}") < HILL_ORE_P):
                mine_rows.append(("iron", HILL_ORE_RICHNESS, "vein", "", False))

    counts = {}
    out = []
    for kind, lvl, sid, site_id, _hid in raw:
        n = counts.get(kind, 0)
        counts[kind] = n + 1
        out.append({
            "id": f"ind|{county_id}|{kind}|{n}",
            "kind": kind,
            "level": int(lvl),
            "settlement_id": str(sid or ""),
            **({"site_id": site_id} if site_id else {}),
            "worked": 0,
            "master_cid": "",
            "vacant_since": 0,
        })
    for ore, rich, bog, m_site_id, m_hid in mine_rows:
        n = counts.get("mine", 0)
        counts["mine"] = n + 1
        if m_hid and (not m_site_id or m_site_id not in built_site_ids):
            row_lvl = 0
        else:
            row_lvl = max(mine_lvl, 1) if bog == "bog" else mine_lvl
        out.append({
            "id": f"ind|{county_id}|mine|{n}",
            "kind": "mine",
            # tuning 3 + P5a: visible bog iron is dug by the peasants from the first day (half a
            # mine's yield); hidden sites, veins and Mines stay level-0 potentials until opened
            "level": int(row_lvl),
            "settlement_id": "",
            **({"site_id": m_site_id} if m_site_id else {}),
            "worked": 0,
            "master_cid": "",
            "vacant_since": 0,
            "ore": ore,
            "richness": float(rich),
            # a deposit with no Mine POI: "bog" (half yield) or "vein"
            **({"deposit": bog} if bog else {}),
            **({"bog": True} if bog == "bog" else {}),
        })
    return out


# Harbour seeding (scarcity v2.4, F08): the share of other coastal Towns that start with a harbour,
# and the fewest active ports a sea that has any coastal settlement is left with.
HARBOUR_TOWN_SHARE = 0.25
MIN_PORTS_PER_SEA = 2


def plan_harbour_counties(potential: dict) -> list:
    """Counties that start with a harbour, from `sea_lanes.potential_ports` (pure, keyed by
    settlement id: {"county", "component", "rank", "wealth"}). Every coastal City's county;
    in a sea with fewer than 2 coastal Cities, the richest coastal Town (then the next richest
    until the sea has 2 active ports, or runs out of towns); plus HARBOUR_TOWN_SHARE of the other coastal Towns,
    by the keyed roll `seed_harbour|<sid>`. Returns the sorted county ids (City counties
    included - the caller decides whether to write a flag for them)."""
    chosen = set()
    by_comp = {}
    for sid in sorted(potential):
        info = potential[sid]
        by_comp.setdefault(info.get("component"), []).append(sid)
    for comp in sorted(by_comp, key=lambda c: str(c)):
        sids = by_comp[comp]
        for sid in sids:
            if potential[sid].get("rank") == "City":
                chosen.add(potential[sid]["county"])
        for sid in sids:
            if potential[sid].get("rank") != "City" and h01(f"seed_harbour|{sid}") < HARBOUR_TOWN_SHARE:
                chosen.add(potential[sid]["county"])
        towns = sorted((sid for sid in sids if potential[sid].get("rank") != "City"),
                       key=lambda sid: (-float(potential[sid].get("wealth") or 1.0), sid))
        n_cities = sum(1 for sid in sids if potential[sid].get("rank") == "City")
        if n_cities < MIN_PORTS_PER_SEA and towns:
            chosen.add(potential[towns[0]]["county"])    # the richest coastal Town, always
        # Guarantee: richer towns after it until the sea has MIN_PORTS_PER_SEA active ports.
        for sid in towns:
            active = sum(1 for x in sids if potential[x]["county"] in chosen)
            if active >= MIN_PORTS_PER_SEA:
                break
            chosen.add(potential[sid]["county"])
    return sorted(chosen)


# ---------------------------------------------------------------------------
# Pure demand, target, price, food and band math
# ---------------------------------------------------------------------------

def food_pd(stock: dict) -> int:
    """Total food person-days held in `stock`."""
    if not stock:
        return 0
    total = 0.0
    for g, units in stock.items():
        if g in GOODS and GOODS[g][2] > 0 and units and float(units) > 0:
            total += float(units) * float(GOODS[g][2])
    return int(round(total))


def eat_from_stock(stock: dict, pd: float, drop_zero: bool = False) -> int:
    """Consume up to `pd` person-days of food from `stock` in EAT_ORDER.
    Mutates `stock` (rounding remaining units to 2 decimals) and returns
    integer person-days eaten."""
    if not stock or pd <= 0:
        return 0
    need_pd = float(pd)
    eaten_pd = 0.0
    for g in EAT_ORDER:
        if need_pd <= 0:
            break
        have = float(stock.get(g, 0.0) or 0.0)
        if have <= 0:
            continue
        pd_per = float(GOODS[g][2])
        avail_pd = have * pd_per
        if avail_pd <= need_pd + 1e-9:
            if drop_zero:
                stock.pop(g, None)
            else:
                stock[g] = 0.0
            eaten_pd += avail_pd
            need_pd = max(0.0, need_pd - avail_pd)
        else:
            rem = round(max(0.0, have - (need_pd / pd_per)), 2)
            taken = have - rem
            if rem > 0 or not drop_zero:
                stock[g] = rem
            else:
                stock.pop(g, None)
            eaten_pd += taken * pd_per
            need_pd = 0.0
            break
    return min(int(round(pd)), int(round(eaten_pd)))


def weeks_to_harvest(d) -> float:
    """Weeks from date `d` to the next 1 September (in 1..52)."""
    if hasattr(d, "date"):
        d = d.date()
    if not isinstance(d, datetime.date):
        d = datetime.date(1066, 1, 1)
    target_year = d.year if d < datetime.date(d.year, 9, 1) else d.year + 1
    next_sep = datetime.date(target_year, 9, 1)
    days = max(1, (next_sep - d).days)
    return min(52.0, max(1.0, days / 7.0))


def weekly_food_need(people_total: int) -> float:
    """Person-days a week the county eats. `people_total` is the county's MOUTHS - adults plus
    CHILD_FOOD_SHARE per child, manpower.effective_mouths (F5/S2) - the one food denominator that
    food_band, raw_target, comfort_week_demand and the stores view all pass through here."""
    return max(1.0, float(people_total or 0) * WEEKLY_NEED_PER_PERSON)


def weekly_luxury_demand(people_total: int) -> dict:
    tot = max(0.0, float(people_total or 0))
    if tot < LUXURY_MIN_PEOPLE:
        return {g: 0.0 for g in LUXURY_DEMAND_PER_100}
    p100 = tot / 100.0
    return {g: rate * p100 for g, rate in LUXURY_DEMAND_PER_100.items()}


def folk_prosperity(folk_d, people_total, per_head) -> float:
    """The county folk's means as a demand multiplier (scarcity v2.19 item 5): 0.0 while their purse
    is under the reserve (`people_total` x `per_head`, econ.FOLK_D_PER_HEAD), else
    1 + FOLK_SPARE_DEMAND x ln(1 + spare pence a head / per_head). A county with no people is 1.0.
    Pure; the caller gates (luxuries) or floors at 1.0 (the needs) as the good requires."""
    people = max(0, int(people_total or 0))
    ph = float(per_head or 0)
    if people <= 0 or ph <= 0.0:
        return 1.0
    spare = float(folk_d or 0) - people * ph
    if spare < 0.0:
        return 0.0
    return 1.0 + FOLK_SPARE_DEMAND * math.log1p(spare / people / ph)


def weekly_nonfood_demand(people_total: int, arms_pool: int = 0, industries=(),
                          works_n: int = 0, month=None, wants=(), prosper: float = 1.0) -> dict:
    """Weekly household and upkeep demand for the non-food goods. `industries` tells
    whether a weaver spins the county's wool (else the households do); `works_n` is the
    county's built works (stone and timber upkeep in kind); `month` is 1..12 for the
    winter charcoal, or None for the year's average (what a target is sized on); `wants`
    are the county's named luxury wants (scarcity v2.5): each is demanded NAMED_WANT_MULT
    times over, and even by a county under the luxury floor. `prosper` is the folk's means
    (folk_prosperity, v2.19 item 5): the households' own goods are multiplied by it but never
    fall below the plain need (the staples are needs), the luxuries are multiplied by it outright
    (0 below the reserve: a county that cannot spare a penny wants no wine); the arms and the
    works' upkeep in kind are not the households' and do not move."""
    tot = max(0.0, float(people_total or 0))
    p100 = tot / 100.0
    a100 = max(0.0, float(arms_pool or 0)) / 100.0
    hh = max(1.0, float(prosper))
    out = {g: rate * p100 * hh for g, rate in NONFOOD_DEMAND_PER_100.items()}
    out["arms_crate"] = ARMS_DEMAND_PER_100 * a100
    out["iron_bar"] = HOUSEHOLD_IRON_PER_100 * p100 * hh
    has_weaver = any(
        isinstance(i, dict) and i.get("kind") == "weaver" and int(i.get("level") or 0) > 0
        for i in (industries or ())
    )
    out["wool_sack"] = 0.0 if has_weaver else HOUSEHOLD_WOOL_PER_100 * p100 * hh
    if month is None:
        winter = len(WINTER_MONTHS) / 12.0
    else:
        winter = 1.0 if int(month) in WINTER_MONTHS else 0.0
    out["charcoal_load"] = HOUSEHOLD_CHARCOAL_PER_100 * p100 * winter * hh
    n_works = max(0, int(works_n or 0))
    out["stone_load"] = WORK_UPKEEP_STONE * n_works
    out["timber_load"] = out.get("timber_load", 0.0) + WORK_UPKEEP_TIMBER * n_works
    wanted = {g for g in (wants or ()) if g in LUXURY_DEMAND_PER_100}
    lux = max(0.0, float(prosper))
    for g, rate in LUXURY_DEMAND_PER_100.items():
        if tot >= LUXURY_MIN_PEOPLE or g in wanted:
            out[g] = rate * p100 * (NAMED_WANT_MULT if g in wanted else 1.0) * lux
    return out


def weekly_industry_input_demand(industries: list, has_sea: bool = False) -> dict:
    """Weekly inputs demanded at full capacity by `industries`."""
    out = {}
    for ind in (industries or ()):
        if not isinstance(ind, dict):
            continue
        kind = ind.get("kind")
        lvl = int(ind.get("level") or 0)
        if kind not in INDUSTRIES or lvl <= 0:
            continue
        cap = float(lvl * industry_cap(kind, has_sea=has_sea))
        recipes = INDUSTRIES[kind]["recipes"]
        if not recipes:
            continue
        share = cap / float(len(recipes))
        for inputs, _outputs in recipes:
            for g, qty in inputs.items():
                out[g] = out.get(g, 0.0) + share * float(qty)
    return out


def raw_target(good: str, people_total: int, arms_pool: int = 0,
               industries: list = (), has_sea: bool = False, works_n: int = 0,
               wants=(), prosper: float = 1.0) -> float:
    """Unclamped target stock for `good` (0.0 when nothing in the county demands it):
    8 weeks of consumer/food-share demand, plus 4 weeks of industry input use. `prosper`
    (folk_prosperity) lifts the comforts' share of the food and the households' non-food
    demand; it never lowers a food's share (the bakers and brewers do not stop for a poor purse)."""
    if good not in GOODS:
        return 0.0
    ind_in = weekly_industry_input_demand(industries, has_sea=has_sea).get(good, 0.0)
    if is_food(good):
        need_wk = weekly_food_need(people_total)
        share = FOOD_SHARES.get(good, 0.0)
        if good in COMFORT_GOODS:
            share *= max(1.0, float(prosper))
        return 8.0 * (need_wk * share) / float(GOODS[good][2]) + 4.0 * ind_in
    cons = weekly_nonfood_demand(people_total, arms_pool, industries, works_n,
                                 wants=wants, prosper=prosper).get(good, 0.0)
    return 8.0 * cons + 4.0 * ind_in


def target_for_good(good: str, people_total: int, arms_pool: int = 0,
                    industries: list = (), has_sea: bool = False, works_n: int = 0,
                    wants=()) -> float:
    """Target stock for `good` (at least 1.0 when undemanded, so a surplus prices low)."""
    rt = raw_target(good, people_total, arms_pool, industries, has_sea=has_sea, works_n=works_n,
                    wants=wants)
    return rt if rt > 0.0 else 1.0


def targets_for_county(people_total: int, arms_pool: int = 0,
                       industries: list = (), has_sea: bool = False, works_n: int = 0,
                       wants=()) -> dict:
    return {
        g: target_for_good(g, people_total, arms_pool, industries, has_sea=has_sea, works_n=works_n,
                           wants=wants)
        for g in GOODS
    }


# ---------------------------------------------------------------------------
# Wants and prosperity (scarcity v2.5): pure rolls and thresholds
# ---------------------------------------------------------------------------

def comfort_week_demand(good: str, people_total: int, prosper: float = 1.0) -> float:
    """Units of a comfort (ale, bread, salt fish) the county's folk would eat in a week: its
    FOOD_SHARES share of the weekly food need, x the folk's means (`prosper`, folk_prosperity,
    v2.19 item 5). A comfort is 'met' for the week when the store held half of this before the
    folk ate (the same half as a staple). A folk under its reserve cannot afford the comforts:
    0, never met."""
    if good not in COMFORT_GOODS or int(people_total or 0) <= 0:
        return 0.0
    return (FOOD_SHARES.get(good, 0.0) * weekly_food_need(people_total) / float(GOODS[good][2])
            * max(0.0, float(prosper)))


# The domestic luxuries: the industry that makes each (spices are only ever imported). A kind in
# SITE_BOUND_KINDS can only be raised where world-gen seeded a site for it (geography decides).
LUXURY_MAKERS = {"furs_bale": "hunting_lodge", "wine_cask": "vineyard"}
SITE_BOUND_KINDS = ("hunting_lodge", "vineyard")


def _want_rank(county_id: str, good: str, year: int, tag: str) -> tuple:
    return (h01(f"lux_{tag}|{county_id}|{good}|{int(year)}"), good)


def roll_named_wants(county_id: str, year: int, people_total: int) -> list:
    """The luxuries a county craves, rolled at seed (keyed on county + year): 1, or 2 with
    probability LUX_WANT_TWO_P (LUX_WANT_TWO_P_CITY for a city-sized county). [] under the luxury
    floor - only towns and cities have named wants. Sorted in LUXURY_GOODS order."""
    if int(people_total or 0) < LUXURY_MIN_PEOPLE:
        return []
    p_two = LUX_WANT_TWO_P_CITY if int(people_total) >= LUX_WANT_CITY_PEOPLE else LUX_WANT_TWO_P
    n = 2 if h01(f"lux_n|{county_id}|{int(year)}") < p_two else 1
    ranked = sorted(LUXURY_GOODS, key=lambda g: _want_rank(county_id, g, year, "want"))
    keep = set(ranked[:n])
    return [g for g in LUXURY_GOODS if g in keep]


def drift_named_wants(county_id: str, year: int, current, people_total: int) -> list:
    """The year's drift of a county's wants: each one changes at LUX_WANT_DRIFT_P (a keyed roll on
    county + year + good) to a luxury it does not already crave. A county that has fallen under
    LUX_WANT_KEEP_PEOPLE loses them all; one with none that has grown past the floor rolls afresh."""
    cur = [g for g in LUXURY_GOODS if g in set(current or ())]
    if int(people_total or 0) < (LUX_WANT_KEEP_PEOPLE if cur else LUXURY_MIN_PEOPLE):
        return []
    if not cur:
        return roll_named_wants(county_id, year, people_total)
    held = set(cur)
    for g in cur:
        if h01(f"lux_drift|{county_id}|{int(year)}|{g}") >= LUX_WANT_DRIFT_P:
            continue
        options = sorted((x for x in LUXURY_GOODS if x not in held),
                         key=lambda x: _want_rank(county_id, x, year, "new"))
        if options:
            held.discard(g)
            held.add(options[0])
    return [g for g in LUXURY_GOODS if g in held]


def render_mod_of(named_met: int, all_met: bool, band: str) -> float:
    """The render modifier a county's wants earn (scarcity v2.5): +5% while any named want is met,
    +10% while every want is, none while the county is in dearth or famine (a feast is no comfort
    to the starving). Clamped to +/- RENDER_MOD_MAX. Only a boon: an unmet want costs nothing."""
    if band in (BAND_DEARTH, BAND_FAMINE):
        return 0.0
    m = RENDER_MOD_ALL if all_met else (RENDER_MOD_NAMED if int(named_met or 0) > 0 else 0.0)
    return round(max(-RENDER_MOD_MAX, min(RENDER_MOD_MAX, m)), 2)


def price_mult(stock_units: float, target: float, demanded: bool = True) -> float:
    """Price multiplier on the catalog base:
    clamp((target / max(stock, 0.1*target)) ** 0.6, PRICE_MULT_MIN, PRICE_MULT_MAX).
    For a good with no local demand (demanded=False), target=1 and stock<=1
    stays at 1.0 while a surplus (stock>1) drops toward the floor."""
    stk = max(0.0, float(stock_units or 0.0))
    if not demanded:
        denom = max(stk, 1.0)
        mult = (1.0 / denom) ** 0.6
        return max(PRICE_MULT_MIN, min(PRICE_MULT_MAX, mult))
    tgt = max(1.0, float(target or 1.0)) if float(target or 0.0) <= 0 else float(target)
    denom = max(stk, 0.1 * tgt)
    mult = (tgt / denom) ** 0.6
    return max(PRICE_MULT_MIN, min(PRICE_MULT_MAX, mult))


# Economy round 2 (G): the summer garden and the wild forage. Folk eat from their plots, hedges
# and woods before they touch the barn: this share of the week's need is met off the store, by
# month (a thin spring, a rich August, the orchards of September and October, nothing in
# winter). It is never stored or sold - it is just a smaller draw on the barn.
GARDEN_SHARE = {5: 0.10, 6: 0.25, 7: 0.40, 8: 0.50, 9: 0.30, 10: 0.15}
GARDEN_MAX_SHARE = 0.60       # whatever the land factor says, gardens never feed more than this
ROT_CUT = 0.40                # stewardship (R1): rot x (1 - ROT_CUT x eff/20) in the stores and barns


def garden_share(month, land_factor: float = 1.0) -> float:
    """Share of a week's food need the gardens and forage cover in `month` (1-12), scaled by the
    county's land factor (forest and rivers a little more, mountains less; default 1.0)."""
    try:
        base = float(GARDEN_SHARE.get(int(month), 0.0))
    except Exception:
        return 0.0
    return max(0.0, min(GARDEN_MAX_SHARE, base * float(land_factor)))


def rot_steward_mult(eff) -> float:
    """What a steward of effective skill `eff` (0 = none: neutral) leaves of the rot rate."""
    return 1.0 - ROT_CUT * max(0.0, min(20.0, float(eff or 0))) / 20.0


def food_band(stock: dict, people_total: int, d, garden_land: float = 1.0) -> str:
    """Food band of a county from its store person-days vs weekly need and
    weeks to the next 1 September. The need is the week's need LESS what the gardens and forage
    cover this month (garden_land = the county's land factor; 3-arg callers get the default 1.0)."""
    need = weekly_food_need(people_total) * (1.0 - garden_share(getattr(d, "month", 0), garden_land))
    weeks_left = float(food_pd(stock)) / need
    w_to_h = max(1.0, weeks_to_harvest(d))
    r = weeks_left / w_to_h
    if r >= 1.5 and weeks_left >= 12.0:
        return BAND_PLENTY
    if r >= 1.0:
        return BAND_ENOUGH
    if r >= 0.6:
        return BAND_LEAN
    if r >= 0.25:
        return BAND_DEARTH
    return BAND_FAMINE
