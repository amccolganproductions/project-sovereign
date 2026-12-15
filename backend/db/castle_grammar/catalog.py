"""Room catalog for the castle-layout grammar.

Defines the spatial, functional, and decorative specification for every
room archetype that can appear in a procedural castle layout across fort tiers 1-5.
This is a pure data module with no runtime dependencies beyond standard typing.
"""
from typing import Any


CLASSES: tuple[str, ...] = (
    "state",
    "service",
    "lodging",
    "defence",
    "sacred",
    "outdoor",
    "circulation",
    "storage",
)
"""The eight functional classes governing castle room allocation and zoning."""


ROOM_CATALOG: dict[str, dict[str, Any]] = {
    # -------------------------------------------------------------------------
    # ESSENTIAL EVERY TIER (1-5)
    # -------------------------------------------------------------------------
    "great_hall": {
        "role": "great_hall",
        "cls": "state",
        "names": ["Great Hall"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((9.0, 12.0), (14.0, 22.0)),
        "zone": "hall",
        "z": "ground",
        "windows": "both",
        "privacy": 1,
        "furnish": "great_hall",
        "style_kind": None,
    },
    "kitchen": {
        "role": "kitchen",
        "cls": "service",
        "names": ["Kitchen", "Great Kitchen"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (6.0, 9.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "kitchen",
        "style_kind": None,
    },
    "buttery": {
        "role": "buttery",
        "cls": "service",
        "names": ["Buttery"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "buttery",
        "style_kind": None,
    },
    "pantry": {
        "role": "pantry",
        "cls": "service",
        "names": ["Pantry"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "pantry",
        "style_kind": None,
    },
    "solar": {
        "role": "solar",
        "cls": "state",
        "names": ["Solar"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((4.5, 6.5), (6.0, 8.5)),
        "zone": "state",
        "z": "top",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "chapel": {
        "role": "chapel",
        "cls": "sacred",
        "names": ["Chapel"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (8.0, 12.0)),
        "zone": "sacred",
        "z": "any",
        "windows": "outer",
        "privacy": 1,
        "furnish": "chapel",
        "style_kind": None,
    },
    "council": {
        "role": "council",
        "cls": "state",
        "names": ["Council Hall", "Council Chamber"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((6.0, 8.0), (8.0, 11.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "council",
        "style_kind": None,
    },
    "guard_room": {
        "role": "guard_room",
        "cls": "defence",
        "names": ["Guard Room"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (5.0, 8.0)),
        "zone": "gate",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "guard_room",
        "style_kind": None,
    },
    "gaol": {
        "role": "gaol",
        "cls": "defence",
        "names": ["Gaol"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "gate",
        "z": "below",
        "windows": "none",
        "privacy": 3,
        "furnish": "service_generic",
        "style_kind": None,
    },
    # THE CELL BLOCK (Realm Statecraft 2.4): never drawn, never laid by an
    # archetype — cells.carve cuts the gaol into its passage and these, each
    # behind its own locked grille. `derived` keeps validate_catalog from
    # asking it for a draw weight (a weight would also shift every optional
    # draw that follows it in the archetypes' rolls).
    "cell": {
        "role": "cell",
        "cls": "defence",
        "names": ["Cell"],
        "essential": (),
        "weight": {},
        "derived": True,
        "size": ((2.0, 2.6), (2.25, 3.0)),
        "zone": "gate",
        "z": "below",
        "windows": "none",
        "privacy": 3,
        "furnish": "cell",
        "style_kind": None,
    },
    "gate_passage": {
        "role": "gate_passage",
        "cls": "circulation",
        "names": ["Gate Passage", "Gatehouse Passage"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((3.5, 4.5), (6.0, 10.0)),
        "zone": "gate",
        "z": "ground",
        "windows": "none",
        "privacy": 0,
        "furnish": "gate_passage",
        "style_kind": None,
    },
    "servant_dorm": {
        "role": "servant_dorm",
        "cls": "lodging",
        "names": ["Servants' Dormitory"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (8.0, 14.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
        "roster": True,
    },
    "stairs": {
        "role": "stairs",
        "cls": "circulation",
        "names": ["Staircase", "Stair Turret"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((2.4, 4.4), (2.4, 4.4)),
        "zone": "any",
        "z": "any",
        "windows": "none",
        "privacy": 0,
        "furnish": None,
        "style_kind": None,
    },
    "garderobe": {
        "role": "garderobe",
        "cls": "service",
        "names": ["Garderobe", "Privy"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((1.5, 2.2), (1.5, 2.5)),
        "zone": "any",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "garderobe",
        "style_kind": None,
    },
    "undercroft": {
        "role": "undercroft",
        "cls": "storage",
        "names": ["Undercroft", "Vault"],
        "essential": (1, 2, 3, 4, 5),
        "weight": {},
        "size": ((8.0, 12.0), (12.0, 20.0)),
        "zone": "any",
        "z": "below",
        "windows": "none",
        "privacy": 2,
        "furnish": "undercroft",
        "style_kind": None,
    },
    "courtyard": {
        "role": "courtyard",
        "cls": "outdoor",
        "names": ["Courtyard"],
        "essential": (2, 3, 4, 5),
        "weight": {},
        "size": ((18.0, 40.0), (18.0, 40.0)),
        "zone": "any",
        "z": "ground",
        "windows": "none",
        "privacy": 0,
        "furnish": "courtyard",
        "style_kind": "courtyard",
    },

    # -------------------------------------------------------------------------
    # ESSENTIAL FROM TIER 3 (3, 4, 5)
    # -------------------------------------------------------------------------
    "larder": {
        "role": "larder",
        "cls": "service",
        "names": ["Larder", "Meat Larder"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "servery": {
        "role": "servery",
        "cls": "service",
        "names": ["Servery", "Dresser"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.5), (4.0, 6.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "servery",
        "style_kind": None,
    },
    "mural_passage": {
        "role": "mural_passage",
        "cls": "circulation",
        "names": ["Screens Passage", "Mural Passage"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((2.2, 2.6), (6.0, 10.0)),
        "zone": "hall",
        "z": "any",
        "windows": "none",
        "privacy": 0,
        "furnish": None,
        "style_kind": None,
    },
    "war_room": {
        "role": "war_room",
        "cls": "state",
        "names": ["War Room"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (6.0, 9.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "war_room",
        "style_kind": None,
    },
    "porter_lodge": {
        "role": "porter_lodge",
        "cls": "defence",
        "names": ["Porter's Lodge"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "gate",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "porter_lodge",
        "style_kind": None,
    },
    "barracks": {
        "role": "barracks",
        "cls": "defence",
        "names": ["Barracks"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((5.0, 8.0), (8.0, 14.0)),
        "zone": "gate",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "barracks",
        "style_kind": None,
        "roster": True,
    },
    "long_gallery": {
        "role": "long_gallery",
        "cls": "state",
        "names": ["Long Gallery"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (24.0, 40.0)),
        "zone": "state",
        "z": "upper",
        "windows": "both",
        "privacy": 1,
        "furnish": "long_gallery",
        "style_kind": None,
    },
    "wardrobe": {
        "role": "wardrobe",
        "cls": "storage",
        "names": ["Wardrobe", "Great Wardrobe"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.5, 5.0), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "wardrobe",
        "style_kind": None,
    },
    "counting": {
        "role": "counting",
        "cls": "service",
        "names": ["Counting House", "Exchequer"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.5), (3.5, 5.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "counting",
        "style_kind": None,
    },
    "battlements": {
        "role": "battlements",
        "cls": "defence",
        "names": ["Battlements", "Wall Walk"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((2.0, 3.0), (8.0, 20.0)),
        "zone": "any",
        "z": "top",
        "windows": "both",
        "privacy": 2,
        "furnish": "battlements",
        "style_kind": None,
    },
    "wine_cellar": {
        "role": "wine_cellar",
        "cls": "storage",
        "names": ["Wine Cellar"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (6.0, 10.0)),
        "zone": "any",
        "z": "below",
        "windows": "none",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },

    # -------------------------------------------------------------------------
    # ESSENTIAL FROM TIER 4 (4, 5)
    # -------------------------------------------------------------------------
    "great_chamber": {
        "role": "great_chamber",
        "cls": "state",
        "names": ["Great Chamber", "Round Chamber"],
        "essential": (4, 5),
        "weight": {},
        "size": ((6.0, 8.0), (8.0, 12.0)),
        "zone": "state",
        "z": "upper",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "antechamber": {
        "role": "antechamber",
        "cls": "state",
        "names": ["Antechamber", "Outer Chamber"],
        "essential": (4, 5),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "state_chamber": {
        "role": "state_chamber",
        "cls": "state",
        "names": ["State Chamber", "Presence Chamber"],
        "essential": (4, 5),
        "weight": {},
        "size": ((6.0, 8.0), (8.0, 11.0)),
        "zone": "state",
        "z": "upper",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "library": {
        "role": "library",
        "cls": "state",
        "names": ["Library"],
        "essential": (4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (5.0, 8.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "nursery": {
        "role": "nursery",
        "cls": "lodging",
        "names": ["Nursery"],
        "essential": (4, 5),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
    },
    "armoury": {
        "role": "armoury",
        "cls": "defence",
        "names": ["Armoury"],
        "essential": (4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (6.0, 10.0)),
        "zone": "gate",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "mews": {
        "role": "mews",
        "cls": "service",
        "names": ["Mews"],
        "essential": (4, 5),
        "weight": {},
        "size": ((3.5, 5.0), (4.0, 7.0)),
        "zone": "any",
        "z": "any",
        "windows": "court",
        "privacy": 2,
        "furnish": "mews",
        "style_kind": None,
    },
    "laundry": {
        "role": "laundry",
        "cls": "service",
        "names": ["Laundry", "Washhouse"],
        "essential": (4, 5),
        "weight": {},
        "size": ((4.0, 6.0), (4.0, 7.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "laundry",
        "style_kind": None,
    },
    "brewhouse": {
        "role": "brewhouse",
        "cls": "service",
        "names": ["Brewhouse"],
        "essential": (4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (6.0, 9.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "brewhouse",
        "style_kind": None,
    },
    "bakehouse": {
        "role": "bakehouse",
        "cls": "service",
        "names": ["Bakehouse"],
        "essential": (4, 5),
        "weight": {},
        "size": ((5.0, 7.0), (6.0, 9.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "bakehouse",
        "style_kind": None,
    },

    # -------------------------------------------------------------------------
    # OPTIONAL ROOMS (weights by tier, 0 where absent)
    # -------------------------------------------------------------------------
    "still_room": {
        "role": "still_room",
        "cls": "service",
        "names": ["Still Room"],
        "essential": (),
        "weight": {3: 0.5, 4: 0.8, 5: 1.0},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "kitchen",
        "z": "any",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "dairy": {
        "role": "dairy",
        "cls": "service",
        "names": ["Dairy"],
        "essential": (),
        "weight": {2: 0.4, 3: 0.7, 4: 0.9, 5: 1.0},
        "size": ((3.5, 5.0), (4.0, 6.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "servants_hall": {
        "role": "servants_hall",
        "cls": "service",
        "names": ["Servants' Hall"],
        "essential": (),
        "weight": {3: 0.5, 4: 0.8, 5: 1.0},
        "size": ((5.0, 7.0), (7.0, 11.0)),
        "zone": "hall",
        "z": "any",
        "windows": "court",
        "privacy": 1,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "steward_room": {
        "role": "steward_room",
        "cls": "service",
        "names": ["Steward's Room", "Steward's Office"],
        "essential": (),
        "weight": {2: 0.3, 3: 0.6, 4: 0.9, 5: 1.0},
        "size": ((3.0, 4.5), (3.5, 5.0)),
        "zone": "any",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "parlour": {
        "role": "parlour",
        "cls": "state",
        "names": ["Parlour"],
        "essential": (),
        "weight": {2: 0.4, 3: 0.7, 4: 0.9, 5: 1.0},
        "size": ((4.0, 5.5), (4.5, 6.5)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "withdrawing_chamber": {
        "role": "withdrawing_chamber",
        "cls": "state",
        "names": ["Withdrawing Chamber"],
        "essential": (),
        "weight": {3: 0.5, 4: 0.8, 5: 1.0},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "state",
        "z": "upper",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "study": {
        "role": "study",
        "cls": "state",
        "names": ["Study"],
        "essential": (),
        "weight": {2: 0.3, 3: 0.6, 4: 0.8, 5: 1.0},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "closet": {
        "role": "closet",
        "cls": "state",
        "names": ["Cabinet", "Closet"],
        "essential": (),
        "weight": {2: 0.3, 3: 0.5, 4: 0.7, 5: 0.9},
        "size": ((2.0, 3.0), (2.5, 3.5)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "parlour_generic",
        "style_kind": None,
    },
    "bay": {
        "role": "bay",
        "cls": "state",
        "names": ["Bay", "Oriel"],
        "essential": (),
        "weight": {},
        "size": ((1.5, 3.0), (1.5, 3.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": None,
        "style_kind": None,
    },
    "oratory": {
        "role": "oratory",
        "cls": "sacred",
        "names": ["Oratory", "Private Oratory"],
        "essential": (),
        "weight": {2: 0.3, 3: 0.5, 4: 0.7, 5: 0.8},
        "size": ((3.0, 4.0), (3.0, 5.0)),
        "zone": "sacred",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chapel",
        "style_kind": None,
    },
    "well_chamber": {
        "role": "well_chamber",
        "cls": "service",
        "names": ["Well Chamber", "Well House"],
        "essential": (),
        "weight": {1: 0.6, 2: 0.8, 3: 0.9, 4: 0.9, 5: 1.0},
        "size": ((3.0, 4.5), (3.0, 4.5)),
        "zone": "any",
        "z": "ground",
        "windows": "none",
        "privacy": 2,
        "furnish": "well_chamber",
        "style_kind": None,
    },
    "smithy": {
        "role": "smithy",
        "cls": "service",
        "names": ["Smithy", "Forge"],
        "essential": (),
        "weight": {2: 0.4, 3: 0.7, 4: 0.9, 5: 1.0},
        "size": ((4.0, 6.0), (5.0, 8.0)),
        "zone": "any",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "stables": {
        "role": "stables",
        "cls": "service",
        "names": ["Stables"],
        "essential": (),
        "weight": {4: 0.8, 5: 1.0},
        "size": ((5.0, 7.0), (8.0, 15.0)),
        "zone": "any",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "kennels": {
        "role": "kennels",
        "cls": "service",
        "names": ["Kennels"],
        "essential": (),
        "weight": {3: 0.4, 4: 0.7, 5: 0.9},
        "size": ((3.5, 5.0), (4.0, 7.0)),
        "zone": "any",
        "z": "ground",
        "windows": "court",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "pleasance": {
        "role": "pleasance",
        "cls": "outdoor",
        "names": ["Pleasance", "Privy Garden"],
        "essential": (),
        "weight": {3: 0.3, 4: 0.6, 5: 0.9},
        "size": ((8.0, 20.0), (8.0, 20.0)),
        "zone": "any",
        "z": "any",
        "windows": "none",
        "privacy": 0,
        "furnish": None,
        "style_kind": "courtyard",
    },
    "chapel_second": {
        "role": "chapel_second",
        "cls": "sacred",
        "names": ["Chantry", "Oratory of the Blessed"],
        "essential": (),
        "weight": {4: 0.4, 5: 0.7},
        "size": ((4.0, 6.0), (6.0, 9.0)),
        "zone": "sacred",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chapel",
        "style_kind": None,
        "name_law_exempt": True,
    },
    "treasury": {
        "role": "treasury",
        "cls": "storage",
        "names": ["Treasury"],
        "essential": (3, 4, 5),
        "weight": {},
        "size": ((3.0, 4.5), (3.5, 5.0)),
        "zone": "any",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "muniment_room": {
        "role": "muniment_room",
        "cls": "storage",
        "names": ["Muniment Room", "Record Room"],
        "essential": (),
        "weight": {3: 0.3, 4: 0.6, 5: 0.8},
        "size": ((3.0, 4.5), (3.5, 5.0)),
        "zone": "state",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "bathhouse": {
        "role": "bathhouse",
        "cls": "service",
        "names": ["Bathhouse"],
        "essential": (),
        "weight": {3: 0.3, 4: 0.6, 5: 0.8},
        "size": ((3.5, 5.0), (4.0, 6.0)),
        "zone": "any",
        "z": "any",
        "windows": "outer",
        "privacy": 2,
        "furnish": "service_generic",
        "style_kind": None,
    },
    "kitchen_court": {
        "role": "kitchen_court",
        "cls": "outdoor",
        "names": ["Service Court", "Back Court"],
        "essential": (),
        "weight": {3: 0.4, 4: 0.7, 5: 0.9},
        "size": ((10.0, 24.0), (10.0, 24.0)),
        "zone": "kitchen",
        "z": "ground",
        "windows": "none",
        "privacy": 0,
        "furnish": None,
        "style_kind": "courtyard",
    },
    "inner_court": {
        "role": "inner_court",
        "cls": "outdoor",
        "names": ["Inner Court", "Upper Ward"],
        "essential": (),
        "weight": {3: 0.4, 4: 0.7, 5: 0.9},
        "size": ((10.0, 24.0), (10.0, 24.0)),
        "zone": "any",
        "z": "ground",
        "windows": "none",
        "privacy": 0,
        "furnish": None,
        "style_kind": "courtyard",
    },

    # -------------------------------------------------------------------------
    # ROSTER-DRIVEN LODGING ROLES (sized by allocator, not procedural draw)
    # -------------------------------------------------------------------------
    "family_chamber": {
        "role": "family_chamber",
        "cls": "lodging",
        "names": ["Bedchamber", "Family Chamber"],
        "essential": (),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
        "roster": True,
    },
    "officer_chamber": {
        "role": "officer_chamber",
        "cls": "lodging",
        "names": ["Officer's Chamber"],
        "essential": (),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
        "roster": True,
    },
    "lodging": {
        "role": "lodging",
        "cls": "lodging",
        "names": ["Lodgings", "Guest Lodging"],
        "essential": (),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
        "roster": True,
    },
    "guest_chamber": {
        "role": "guest_chamber",
        "cls": "lodging",
        "names": ["Guest Chamber"],
        "essential": (),
        "weight": {},
        "size": ((3.4, 4.6), (4.0, 6.0)),
        "zone": "lodging",
        "z": "any",
        "windows": "outer",
        "privacy": 3,
        "furnish": "chamber",
        "style_kind": None,
        "roster": True,
    },
    # THE LOFT (db/castle_lofts, 2026-11-21): never laid by an archetype — the
    # loft pass fills a keep's height over its rooms with it. `derived` keeps
    # validate_catalog from asking it for a draw weight (a weight would shift
    # every optional draw after it in the archetypes' rolls).
    "loft": {
        "role": "loft",
        "cls": "service",
        "names": ["Loft"],
        "essential": (),
        "weight": {},
        "derived": True,
        "size": ((3.0, 30.0), (3.0, 60.0)),
        "zone": "any",
        "z": "top",
        "windows": "outer",
        "privacy": 3,
        "furnish": "loft",
        "style_kind": None,
    },
}
"""Master catalog of castle room roles and their generation properties."""


# -----------------------------------------------------------------------------
# NAME LAWS & RESERVED KEYS
# -----------------------------------------------------------------------------
NAME_LAWS: dict[str, str] = {
    "Solar": "solar",
    "Council": "council",
    "Gaol": "gaol",
    "Great Hall": "great_hall",
    "Chapel": "chapel",
    "Courtyard": "courtyard",
    "Kitchen": "kitchen",
    "Pantry": "pantry",
    "Buttery": "buttery",
}
"""Exclusive vocabulary mappings: word -> single role whose names may contain it."""

RESERVED_PLAN_KEYS: tuple[str, ...] = (
    "solar",
    "courtyard",
    "great_hall",
    "kitchen",
    "gate_passage",
    "council",
)
"""Fixed keys reserved in procedural castle plan dictionaries."""


# -----------------------------------------------------------------------------
# DERIVED INDEXES
# -----------------------------------------------------------------------------
ESSENTIAL_BY_TIER: dict[int, frozenset[str]] = {
    tier: frozenset(
        role
        for role, entry in ROOM_CATALOG.items()
        if tier in entry.get("essential", ())
    )
    for tier in range(1, 6)
}
"""Essential room roles by fort tier (1-5)."""

OPTIONAL_WEIGHTS_BY_TIER: dict[int, dict[str, float]] = {
    tier: {
        **{
            role: entry["weight"][tier]
            for role, entry in ROOM_CATALOG.items()
            if entry.get("weight", {}).get(tier, 0.0) > 0.0
        },
        **({"treasury": 1.0} if tier in ROOM_CATALOG["treasury"].get("essential", ()) else {}),
    }
    for tier in range(1, 6)
}
"""Draw weights for optional rooms by fort tier (1-5)."""

ROLES_BY_CLASS: dict[str, tuple[str, ...]] = {
    cls: tuple(
        role
        for role, entry in ROOM_CATALOG.items()
        if entry.get("cls") == cls
    )
    for cls in CLASSES
}
"""Catalog roles grouped by functional class."""


# -----------------------------------------------------------------------------
# VALIDATION GATE
# -----------------------------------------------------------------------------
def validate_catalog() -> list[str]:
    """Validate ROOM_CATALOG against layout grammar laws and schema constraints.

    Checks:
    - Every role has all required fields.
    - Size ranges satisfy min <= max.
    - Name laws: only designated roles include reserved words.
    - Essential roles have empty weight dicts.
    - Optional non-roster roles have draw weights for at least one tier.
    - Zone, z, and windows values belong to allowed vocabularies.

    Returns:
        List of problem description strings (empty if valid).
    """
    problems: list[str] = []
    required_fields = (
        "role",
        "cls",
        "names",
        "essential",
        "weight",
        "size",
        "zone",
        "z",
        "windows",
        "privacy",
        "furnish",
        "style_kind",
    )
    allowed_zones = {"hall", "kitchen", "state", "lodging", "gate", "sacred", "any"}
    allowed_z = {"ground", "upper", "any", "top", "below"}
    allowed_windows = {"outer", "court", "both", "none"}

    for role, entry in ROOM_CATALOG.items():
        if entry.get("role") != role:
            problems.append(
                f"Role key mismatch: catalog key '{role}' != entry role '{entry.get('role')}'"
            )
        for field in required_fields:
            if field not in entry:
                problems.append(f"Role '{role}' is missing required field '{field}'")

        if entry.get("cls") not in CLASSES:
            problems.append(
                f"Role '{role}' has invalid cls '{entry.get('cls')}' (expected one of {CLASSES})"
            )

        # Size check: ((w_min, w_max), (l_min, l_max))
        size = entry.get("size")
        if (
            isinstance(size, (tuple, list))
            and len(size) == 2
            and isinstance(size[0], (tuple, list))
            and len(size[0]) == 2
            and isinstance(size[1], (tuple, list))
            and len(size[1]) == 2
        ):
            (w_min, w_max), (l_min, l_max) = size
            if w_min > w_max:
                problems.append(f"Role '{role}' size width min {w_min} > max {w_max}")
            if l_min > l_max:
                problems.append(f"Role '{role}' size length min {l_min} > max {l_max}")
        else:
            problems.append(f"Role '{role}' has malformed size tuple: {size}")

        # Essential vs weight check
        essential = entry.get("essential")
        weight = entry.get("weight")
        is_roster = bool(entry.get("roster")) or bool(entry.get("derived"))

        if essential and weight:
            problems.append(f"Essential role '{role}' must have empty weight, got {weight}")
        elif not essential and not is_roster:
            if not weight or not any(w > 0 for w in weight.values()):
                problems.append(f"Optional role '{role}' has no draw weight for any tier")

        # Zone, z, windows, privacy check
        if entry.get("zone") not in allowed_zones:
            problems.append(
                f"Role '{role}' has invalid zone '{entry.get('zone')}' (allowed: {allowed_zones})"
            )
        if entry.get("z") not in allowed_z:
            problems.append(
                f"Role '{role}' has invalid z '{entry.get('z')}' (allowed: {allowed_z})"
            )
        if entry.get("windows") not in allowed_windows:
            problems.append(
                f"Role '{role}' has invalid windows '{entry.get('windows')}' (allowed: {allowed_windows})"
            )
        if entry.get("privacy") not in (0, 1, 2, 3):
            problems.append(
                f"Role '{role}' has invalid privacy '{entry.get('privacy')}' (expected 0-3)"
            )

    # Name laws check
    for word, target_role in NAME_LAWS.items():
        if target_role not in ROOM_CATALOG:
            problems.append(
                f"NAME_LAWS target role '{target_role}' for '{word}' is missing from catalog"
            )
            continue

        target_names = ROOM_CATALOG[target_role].get("names", [])
        if not any(word.lower() in name.lower() for name in target_names):
            problems.append(
                f"Role '{target_role}' names {target_names} do not contain required word '{word}'"
            )

        for other_role, other_entry in ROOM_CATALOG.items():
            if other_role == target_role or other_entry.get("name_law_exempt"):
                continue
            for name in other_entry.get("names", []):
                if word.lower() in name.lower():
                    problems.append(
                        f"Name law violation: role '{other_role}' name '{name}' contains '{word}' "
                        f"reserved exclusively for role '{target_role}'"
                    )

    return problems
