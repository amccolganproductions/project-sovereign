"""Rarity weights and spawn chances for what the land gives at world forge (Package P1).

Pure data and arithmetic used by `poi_generator` during world generation (new
worlds only; nothing is ever added after forge, with no per-world guarantee or
cap).
"""

ORE_WEIGHTS = {
    "Iron": 40,
    "Copper": 22,
    "Silver": 8,
    "Gold": 6,
    "Gemstone": 4,
}

MINE_CHANCE = 0.4
MINE_CHANCE_MAX = 0.85
MINE_AREA_EXP = 0.5


def mine_chance(area_factor=1.0):
    """Probability a mountain county receives a Mine at forge: min(0.85, 0.4 * area_factor ** 0.5)."""
    return min(MINE_CHANCE_MAX, MINE_CHANCE * (max(0.0, float(area_factor)) ** MINE_AREA_EXP))


FLAVOUR_SCALE = 1.0

KIND_WEIGHT = {
    "Logging Camp": 1.5,
    "Shepherd's Hut": 1.5,
    "Grazing Pasture": 1.5,
    "Fishing Shack": 4.0,
    "Watermill": 4.0,
    "Windmill": 1.0,
    "Farmstead": 1.0,
    "Salt Pans": 1.0,
    "Hunter's Cabin": 1.0,
    "Quarry": 0.8,
    "Charcoal Burner's Kiln": 0.8,
    # Flavour kind overridden here: its base weight of 30 across Coastline,
    # Beach and Cliffs made it the single commonest landmark in the world.
    "Lighthouse": 0.35,
}


def kind_multiplier(kind):
    """Multiplier applied to a BIOME_LOCATIONS kind's per-biome integer weight."""
    return KIND_WEIGHT.get(kind, FLAVOUR_SCALE)


def scale_biome_choices(choices):
    """Scale `[(kind, weight), ...]` by `kind_multiplier` without reordering."""
    return [(kind, weight * kind_multiplier(kind)) for kind, weight in choices]


FORGED_KINDS = ("Iron Bog", "Vineyard")

BOG_IRON_CHANCE = 0.70
VEIN_IRON_CHANCE = 0.35

HIDDEN_SHARE = {
    "mine:Iron": 0.55,
    "mine:Copper": 0.55,
    "mine:Silver": 0.75,
    "mine:Gold": 0.85,
    "mine:Gemstone": 0.85,
    "Quarry": 0.25,
    "Salt Pans": 0.20,
    "Iron Bog": 0.30,
}


def hidden_share(key):
    """Share of forged economic sites of `key` (`kind` or `'mine:<Ore>'`) that spawn hidden."""
    return float(HIDDEN_SHARE.get(key, 0.0))


RIVER_POINT_MIN = 1
RIVER_POINT_MIN_COUNT = 3
RIVER_POINT_SHARE = 0.30

COAST_POINT_MIN = 1
COAST_POINT_SHARE = 0.25
