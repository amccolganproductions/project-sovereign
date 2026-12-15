"""Structured outfit values and description generator for Project Sovereign (14th-century England, 1300-1400).

Spike for dressing 3D faceless mannequins from combinatorial, structured values,
reversing the previous prose-first Character.clothing pattern.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

# =============================================================================
# 1. CATALOGUE
# =============================================================================

# Slots: "under", "body", "over", "outer", "head", "legs", "feet", "belt".
# Garment IDs are exact templates for the 3D pipeline.
# Note on conservative reading: "bare" is listed in CATALOGUE under slot "head"
# and also used in "feet" for unshod characters.
CATALOGUE: dict[str, dict[str, Any]] = {
    # Body layer
    "kirtle": {
        "slot": "body",
        "who": "women",
        "params": {
            "len": ["floor"],
            "sleeve": ["tight"],
            "trim": [None, "fur", "ermine", "vair", "gilt_buttons", "embroidered_hem"],
            "pattern": ["plain", "mi_parti", "striped_hem"],
        },
    },
    "cotehardie": {
        "slot": "body",
        "who": "all",
        "params": {
            "len": ["hip", "knee", "floor"],
            "sleeve": ["tight", "wide"],
            "trim": [None, "fur", "ermine", "vair", "gilt_buttons", "embroidered_hem"],
            "pattern": ["plain", "mi_parti", "striped_hem"],
        },
    },
    "cote": {
        "slot": "body",
        "who": "all",
        "params": {
            "len": ["knee", "ankle"],
            "sleeve": ["tight", "wide"],
            "trim": [None, "embroidered_hem"],
            "pattern": ["plain", "striped_hem"],
        },
    },
    "habit": {
        "slot": "body",
        "who": "clergy",
        "params": {
            "len": ["floor"],
            "sleeve": ["wide"],
            "trim": [None],
            "pattern": ["plain"],
        },
    },
    "hauberk": {
        "slot": "body",
        "who": "martial",
        "params": {
            "len": ["knee"],
            "sleeve": ["tight", "short"],
            "trim": [None],
            "pattern": ["plain"],
        },
    },
    "swaddling": {
        "slot": "body",
        "who": "infants",
        "params": {
            "len": ["floor"],
            "pattern": ["plain"],
        },
    },
    # Over layer
    "surcoat_sideless": {
        "slot": "over",
        "who": "noble_women",
        "params": {
            "len": ["floor"],
            "trim": [None, "fur", "ermine", "vair"],
            "pattern": ["plain"],
        },
    },
    "jupon": {
        "slot": "over",
        "who": "martial",
        "params": {
            "len": ["hip"],
            "trim": [None, "gilt_buttons"],
            "pattern": ["plain", "mi_parti"],
        },
    },
    "apron": {
        "slot": "over",
        "who": "women",
        "params": {
            "len": ["calf", "knee"],
            "pattern": ["plain"],
        },
    },
    "scapular": {
        "slot": "over",
        "who": "clergy",
        "params": {
            "len": ["floor", "ankle"],
            "pattern": ["plain"],
        },
    },
    # Outer layer
    "mantle": {
        "slot": "outer",
        "who": "all",
        "params": {
            "len": ["calf", "ankle"],
            "trim": [None, "fur", "ermine", "vair", "embroidered_hem"],
            "pattern": ["plain"],
        },
    },
    "houppelande": {
        "slot": "outer",
        "who": "noble",
        "params": {
            "len": ["knee", "floor"],
            "sleeve": ["wide"],
            "trim": [None, "fur", "ermine", "vair"],
            "pattern": ["plain"],
        },
    },
    # Head
    "veil_wimple": {
        "slot": "head",
        "who": "women",
        "params": {"pattern": ["plain"]},
    },
    "veil": {
        "slot": "head",
        "who": "women",
        "params": {"pattern": ["plain"]},
    },
    "barbette_fillet": {
        "slot": "head",
        "who": "noble_women",
        "params": {"pattern": ["plain"]},
    },
    "chaperon": {
        "slot": "head",
        "who": "all",
        "params": {
            "wear": ["up", "down"],
            "pattern": ["plain", "mi_parti"],
        },
    },
    "coif": {
        "slot": "head",
        "who": "all",
        "params": {"pattern": ["plain"]},
    },
    "cowl": {
        "slot": "head",
        "who": "clergy",
        "params": {
            "wear": ["down", "up"],
            "pattern": ["plain"],
        },
    },
    "bare": {
        "slot": "head",  # Also represents unshod feet (see conservative reading note)
        "who": "all",
        "params": {},
    },
    # Legs
    "hose": {
        "slot": "legs",
        "who": "men",
        "params": {"pattern": ["plain", "mi_parti"]},
    },
    # Feet
    "shoes": {
        "slot": "feet",
        "who": "all",
        "params": {},
    },
    "boots": {
        "slot": "feet",
        "who": "all",
        "params": {"len": ["calf", "knee"]},
    },
    "sandals": {
        "slot": "feet",
        "who": "clergy",
        "params": {},
    },
    # Belt
    "hip_belt": {
        "slot": "belt",
        "who": "men",
        "params": {"trim": [None, "gilt_buttons"]},
    },
    "waist_belt": {
        "slot": "belt",
        "who": "all",
        "params": {"trim": [None]},
    },
    "girdle": {
        "slot": "belt",
        "who": "women",
        "params": {"trim": [None, "embroidered_hem"]},
    },
    "cord": {
        "slot": "belt",
        "who": "clergy",
        "params": {},
    },
}

# =============================================================================
# 2. DYES AND FABRICS
# =============================================================================

# Historically plausible hexes for fourteenth-century England (22 dyes total: 18-26 range).
DYES: dict[str, dict[str, Any]] = {
    # Tier 0: Undyed / cheap
    "undyed grey": {"hex": "#8a8886", "tier": 0},
    "undyed fawn": {"hex": "#b5a48b", "tier": 0},
    "bleached linen": {"hex": "#f4f0ea", "tier": 0},
    "unbleached linen": {"hex": "#e2dac5", "tier": 0},
    # Tier 1: Common dyes
    "russet": {"hex": "#7a4b3a", "tier": 1},
    "woad blue": {"hex": "#3b6a88", "tier": 1},
    "madder red": {"hex": "#9b382c", "tier": 1},
    "weld yellow": {"hex": "#c9a83e", "tier": 1},
    "woad-and-weld green": {"hex": "#4d6642", "tier": 1},
    "tawny": {"hex": "#a05a2c", "tier": 1},
    "walnut brown": {"hex": "#5c4033", "tier": 1},
    # Tier 2: Good dyes
    "azure": {"hex": "#1c528a", "tier": 2},
    "murrey": {"hex": "#6b2d42", "tier": 2},
    "sanguine": {"hex": "#882d2d", "tier": 2},
    "deep green": {"hex": "#244b2f", "tier": 2},
    "violet-grey": {"hex": "#5c5264", "tier": 2},
    "slate blue": {"hex": "#435d75", "tier": 2},
    # Tier 3: Costly luxury dyes
    "kermes scarlet": {"hex": "#a81c1c", "tier": 3},
    "black": {"hex": "#1a1a1a", "tier": 3},
    "crimson": {"hex": "#7e1929", "tier": 3},
    "royal purple": {"hex": "#4b1e4a", "tier": 3},
    "cloth-of-gold": {"hex": "#d4af37", "tier": 3},
}

FABRICS: dict[str, dict[str, int]] = {
    "linen": {"tier": 0},
    "wool": {"tier": 1},
    "fine wool": {"tier": 2},
    "mail": {"tier": 2},
    "silk": {"tier": 3},
    "velvet": {"tier": 3},
}

# =============================================================================
# STATION AND ROYALTY RESOLUTION
# =============================================================================

def _resolve_station_and_royal(soul: dict[str, Any]) -> tuple[str, bool]:
    """Resolve station and royal status, attempting backend/db import with local fallback."""
    is_noble = bool(soul.get("is_noble") or soul.get("titles"))
    roles = soul.get("roles")
    if isinstance(roles, str):
        roles_list = [r.strip() for r in roles.split(",") if r.strip()]
    elif isinstance(roles, list):
        roles_list = [str(r).strip() for r in roles]
    else:
        roles_list = []

    titles = soul.get("titles")
    if isinstance(titles, list):
        title_tiers = titles
    elif isinstance(titles, str):
        title_tiers = [titles]
    else:
        title_tiers = []

    # Attempt import from outfit_store
    try:
        here = Path(__file__).resolve()
        for p in [here.parents[2] / "backend", here.parents[3] / "backend"]:
            if p.is_dir() and str(p) not in sys.path:
                sys.path.insert(0, str(p))
            db_p = p / "db"
            if db_p.is_dir() and str(db_p) not in sys.path:
                sys.path.insert(0, str(db_p))
        import outfit_store  # type: ignore

        station = outfit_store.station_of(is_noble, roles_list, titles if isinstance(titles, str) else None)
        royal = outfit_store.is_royal(roles_list, title_tiers)
        return station, royal
    except Exception:
        # Fallback to local keyword rules
        _CLERGY_WORDS = ("chaplain", "priest", "monk", "nun", "abbot", "bishop", "friar",
                         "volkhv", "godi", "priestess", "cleric", "shrine")
        _MERCHANT_WORDS = ("merchant", "innkeeper", "trader", "tavern",
                           "alehouse", "bathhouse", "guildmaster", "monger", "banker")
        _SERVANT_WORDS = ("maid", "kitchen", "servant", "cook", "page", "scullion", "groom")
        _MARTIAL_WORDS = ("marshal", "constable", "captain", "knight", "serjeant",
                          "sergeant", "man-at-arms", "master-at-arms", "warden",
                          "guard", "warrior", "soldier")
        _OFFICER_WORDS = ("steward", "chancellor", "chamberlain", "seneschal", "reeve",
                          "bailiff", "sheriff", "treasurer", "spymaster", "physician",
                          "keeper", "master of")
        _ROYAL_WORDS = ("king", "queen", "emperor", "empress", "prince", "princess")

        blob = " ".join(str(r).lower() for r in roles_list)
        if any(w in blob for w in _CLERGY_WORDS):
            station = "clergy"
        elif any(w in blob for w in _MARTIAL_WORDS):
            station = "martial"
        elif is_noble:
            station = "noble"
        elif any(w in blob for w in _MERCHANT_WORDS):
            station = "merchant"
        elif any(w in blob for w in _OFFICER_WORDS):
            station = "officer"
        elif any(w in blob for w in _SERVANT_WORDS):
            station = "servant"
        else:
            station = "commoner"

        royal = False
        for r in roles_list:
            if str(r).strip().lower() in _ROYAL_WORDS:
                royal = True
                break
        if not royal and title_tiers:
            for t in title_tiers:
                if str(t).strip().lower() in _ROYAL_WORDS:
                    royal = True
                    break
        return station, royal


# =============================================================================
# HELPERS FOR DETERMINISTIC SAMPLING
# =============================================================================

def _pick(items: list[Any], r: float) -> Any:
    """Deterministically pick an element from items using pre-drawn float r in [0.0, 1.0)."""
    idx = int(r * len(items))
    if idx >= len(items):
        idx = len(items) - 1
    return items[idx]


def _filter_dyes(min_tier: int, max_tier: int) -> list[str]:
    return [name for name, info in DYES.items() if min_tier <= info["tier"] <= max_tier]


def _clean_layer(
    g: str,
    slot: str,
    dye: str,
    fabric: str,
    len_: str | None = None,
    sleeve: str | None = None,
    trim: str | None = None,
    pattern: str | None = "plain",
    dye2: str | None = None,
) -> dict[str, Any]:
    layer: dict[str, Any] = {
        "g": g,
        "slot": slot,
        "dye": dye,
        "fabric": fabric,
    }
    if len_ is not None:
        layer["len"] = len_
    if sleeve is not None:
        layer["sleeve"] = sleeve
    if trim is not None:
        layer["trim"] = trim
    if pattern is not None:
        layer["pattern"] = pattern
    if pattern == "mi_parti" and dye2 is not None:
        layer["dye2"] = dye2
    return layer


# =============================================================================
# 3. ROLL OUTFIT
# =============================================================================

def roll_outfit(soul: dict[str, Any]) -> dict[str, Any]:
    """Roll structured outfit values for a soul deterministically.

    Draws every random roll in an unchanging, fixed order at the start so branches
    or small rule adjustments do not reshuffle other rolls.
    """
    cid = soul.get("id", "default")
    rng = random.Random(f"outfit:{cid}")

    # FIXED ORDER UNCONDITIONAL DRAWS: exactly 32 rolls drawn for every soul
    rolls: dict[str, float] = {
        "body_choice": rng.random(),
        "body_len": rng.random(),
        "body_sleeve": rng.random(),
        "body_dye": rng.random(),
        "body_dye2": rng.random(),
        "body_fabric": rng.random(),
        "body_trim": rng.random(),
        "body_pattern": rng.random(),
        "over_choice": rng.random(),
        "over_len": rng.random(),
        "over_sleeve": rng.random(),
        "over_dye": rng.random(),
        "over_dye2": rng.random(),
        "over_fabric": rng.random(),
        "over_trim": rng.random(),
        "over_pattern": rng.random(),
        "outer_choice": rng.random(),
        "outer_len": rng.random(),
        "outer_sleeve": rng.random(),
        "outer_dye": rng.random(),
        "outer_dye2": rng.random(),
        "outer_fabric": rng.random(),
        "outer_trim": rng.random(),
        "outer_pattern": rng.random(),
        "head_choice": rng.random(),
        "head_wear": rng.random(),
        "head_dye": rng.random(),
        "head_fabric": rng.random(),
        "legs_choice": rng.random(),
        "legs_dye": rng.random(),
        "legs_fabric": rng.random(),
        "feet_choice": rng.random(),
        "feet_dye": rng.random(),
        "feet_fabric": rng.random(),
        "belt_choice": rng.random(),
        "belt_dye": rng.random(),
        "belt_fabric": rng.random(),
        "belt_trim": rng.random(),
        "hair_choice": rng.random(),
        "clergy_order": rng.random(),
    }

    gender_str = str(soul.get("gender") or "").lower()
    fem = gender_str.startswith("f")
    age = float(soul.get("age", 25.0))
    station, royal = _resolve_station_and_royal(soul)
    is_noble = bool(soul.get("is_noble") or soul.get("titles") or station == "noble")

    layers: list[dict[str, Any]] = []
    head: dict[str, Any] = {"g": "bare"}
    legs: dict[str, Any] | None = None
    feet: dict[str, Any] = {"g": "shoes", "dye": "russet", "fabric": "wool"}
    belt: dict[str, Any] | None = None
    hair: str = "cropped"

    # Hair resolution helper
    # Mapping physique hair_length to valid hair states
    physique = soul.get("physique") if isinstance(soul.get("physique"), dict) else {}
    plen = str(physique.get("hair_length") or "").lower().strip()

    if age < 2:
        hair = "infant"
    elif station == "clergy" and not fem:
        hair = "tonsure"
    elif plen == "shorn":
        hair = "shorn"
    elif plen == "cropped":
        hair = "cropped"
    elif plen == "collar":
        hair = "rolled_bob" if (not fem or age >= 12) else "cropped"
    elif plen == "shoulder":
        hair = "rolled_bob" if not fem else ("braids_coiled" if age >= 20 else "long_loose")
    elif plen in ("long", "waist"):
        hair = "long_loose" if (not fem or age < 20) else "braids_coiled"
    else:
        if not fem:
            hair = "rolled_bob" if rolls["hair_choice"] < 0.65 else "cropped"
        else:
            hair = "braids_coiled" if age >= 20 else "long_loose"

    # =========================================================================
    # RULE 1: Infants (age < 2): swaddling + coif, nothing else
    # =========================================================================
    if age < 2:
        layers.append(_clean_layer(
            g="swaddling",
            slot="body",
            dye="bleached linen",
            fabric="linen",
            len_="floor",
            pattern="plain",
        ))
        head = {"g": "coif", "fabric": "linen", "dye": "bleached linen"}
        legs = None
        feet = {"g": "bare"}
        belt = None
        return {
            "v": 1,
            "station": station,
            "layers": layers,
            "head": head,
            "legs": legs,
            "feet": feet,
            "belt": belt,
            "hair": hair,
        }

    # =========================================================================
    # RULE 2: Children (age 2-12)
    # =========================================================================
    if 2 <= age <= 12:
        max_dye_tier = 2 if is_noble else 1
        d_pool = _filter_dyes(0, max_dye_tier)
        f_pool = ["fine wool", "wool", "linen"] if is_noble else ["wool", "linen"]

        body_dye = _pick(d_pool, rolls["body_dye"])
        body_fab = _pick(f_pool, rolls["body_fabric"])

        if not fem:
            # Cote (boys knee)
            layers.append(_clean_layer(
                g="cote",
                slot="body",
                dye=body_dye,
                fabric=body_fab,
                len_="knee",
                sleeve="tight",
                pattern="plain",
            ))
            legs = {
                "g": "hose",
                "dye": _pick(d_pool, rolls["legs_dye"]),
                "fabric": "wool",
            }
            belt = {"g": "waist_belt", "dye": "tawny", "fabric": "wool"}
        else:
            # Cote (girls ankle) or kirtle for girls (floor)
            bg = "cote" if rolls["body_choice"] < 0.50 else "kirtle"
            blen = "ankle" if bg == "cote" else "floor"
            layers.append(_clean_layer(
                g=bg,
                slot="body",
                dye=body_dye,
                fabric=body_fab,
                len_=blen,
                sleeve="tight",
                pattern="plain",
            ))
            legs = None
            belt = {"g": "girdle" if is_noble else "waist_belt", "dye": "tawny", "fabric": "wool"}

        # Coif or bare
        if rolls["head_choice"] < 0.50:
            head = {"g": "coif", "dye": "bleached linen", "fabric": "linen"}
        else:
            head = {"g": "bare"}

        # Feet: shoes (or bare if commoner and roll < 0.10)
        if not is_noble and rolls["feet_choice"] < 0.10:
            feet = {"g": "bare"}
        else:
            feet = {
                "g": "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }

        # No houppelande, no mantle unless noble
        if is_noble and rolls["outer_choice"] < 0.40:
            layers.append(_clean_layer(
                g="mantle",
                slot="outer",
                dye=_pick(d_pool, rolls["outer_dye"]),
                fabric=_pick(f_pool, rolls["outer_fabric"]),
                len_="calf",
                pattern="plain",
            ))

    # =========================================================================
    # RULE 3: Noble Women
    # =========================================================================
    elif station == "noble" and fem:
        d_pool = _filter_dyes(3, 3) if royal else _filter_dyes(2, 3)
        f_pool = ["silk", "velvet", "fine wool"]

        kirtle_dye = _pick(d_pool, rolls["body_dye"])
        kirtle_fab = _pick(f_pool, rolls["body_fabric"])
        layers.append(_clean_layer(
            g="kirtle",
            slot="body",
            dye=kirtle_dye,
            fabric=kirtle_fab,
            len_="floor",
            sleeve="tight",
            pattern="plain",
        ))

        # (surcoat_sideless 60% | cotehardie 25% | houppelande 15% if age >= 30)
        # Conservative choice for age < 30: split between surcoat_sideless (60%) and cotehardie (40%)
        over_dye = _pick(d_pool, rolls["over_dye"])
        over_fab = _pick(f_pool, rolls["over_fabric"])

        # Trim fur/ermine/vair likely on the over layer
        if royal:
            over_trim = "ermine"
        elif rolls["over_trim"] < 0.75:
            over_trim = _pick(["fur", "ermine", "vair"], rolls["outer_trim"])
        else:
            over_trim = None

        if age >= 30:
            if rolls["over_choice"] < 0.60:
                layers.append(_clean_layer(
                    g="surcoat_sideless",
                    slot="over",
                    dye=over_dye,
                    fabric=over_fab,
                    len_="floor",
                    trim=over_trim,
                    pattern="plain",
                ))
            elif rolls["over_choice"] < 0.85:
                layers.append(_clean_layer(
                    g="cotehardie",
                    slot="over",
                    dye=over_dye,
                    fabric=over_fab,
                    len_="floor",
                    sleeve="tight",
                    trim=over_trim,
                    pattern="plain",
                ))
            else:
                layers.append(_clean_layer(
                    g="houppelande",
                    slot="outer",
                    dye=over_dye,
                    fabric=over_fab,
                    len_="floor",
                    sleeve="wide",
                    trim=over_trim,
                    pattern="plain",
                ))
        else:
            if rolls["over_choice"] < 0.60:
                layers.append(_clean_layer(
                    g="surcoat_sideless",
                    slot="over",
                    dye=over_dye,
                    fabric=over_fab,
                    len_="floor",
                    trim=over_trim,
                    pattern="plain",
                ))
            else:
                layers.append(_clean_layer(
                    g="cotehardie",
                    slot="over",
                    dye=over_dye,
                    fabric=over_fab,
                    len_="floor",
                    sleeve="tight",
                    trim=over_trim,
                    pattern="plain",
                ))

        # Mantle 40% (unless already wearing an outer houppelande)
        has_houppelande = any(l.get("g") == "houppelande" for l in layers)
        if not has_houppelande and rolls["outer_choice"] < 0.40:
            mantle_trim = "ermine" if royal else (_pick(["fur", "ermine", "vair"], rolls["outer_len"]) if rolls["outer_trim"] < 0.50 else None)
            layers.append(_clean_layer(
                g="mantle",
                slot="outer",
                dye=_pick(d_pool, rolls["outer_dye"]),
                fabric=_pick(f_pool, rolls["outer_fabric"]),
                len_="ankle",
                trim=mantle_trim,
                pattern="plain",
            ))

        # Head: barbette_fillet if unmarried-looking young (age < 20) else veil_wimple 50% / veil 50%
        if age < 20:
            head = {"g": "barbette_fillet", "dye": "bleached linen", "fabric": "linen"}
        elif rolls["head_choice"] < 0.50:
            head = {"g": "veil_wimple", "dye": "bleached linen", "fabric": "linen"}
        else:
            head = {"g": "veil", "dye": "bleached linen", "fabric": "silk"}

        legs = None
        belt = {
            "g": "girdle",
            "dye": "cloth-of-gold" if royal else _pick(d_pool, rolls["belt_dye"]),
            "fabric": "silk",
        }
        feet = {
            "g": "shoes",
            "dye": _pick(d_pool, rolls["feet_dye"]),
            "fabric": "fine wool",
        }

    # =========================================================================
    # RULE 4: Noble Men
    # =========================================================================
    elif station == "noble" and not fem:
        d_pool = _filter_dyes(3, 3) if royal else _filter_dyes(2, 3)
        f_pool = ["fine wool", "silk", "velvet"]

        is_mi_parti = (rolls["body_pattern"] < 0.25)
        body_dye = _pick(d_pool, rolls["body_dye"])
        body_dye2 = None
        if is_mi_parti:
            other_dyes = [d for d in d_pool if d != body_dye] or d_pool
            body_dye2 = _pick(other_dyes, rolls["body_dye2"])

        # cotehardie (hip if age < 35, knee otherwise) + hose + hip_belt, OR houppelande (age >= 35, 40%)
        if age >= 35 and rolls["body_choice"] < 0.40:
            # Houppelande over hip cotehardie
            layers.append(_clean_layer(
                g="cotehardie",
                slot="body",
                dye=body_dye,
                fabric="fine wool",
                len_="hip",
                sleeve="tight",
                pattern="plain",
            ))
            h_trim = "ermine" if royal else (_pick(["fur", "ermine", "vair"], rolls["outer_trim"]) if rolls["outer_len"] < 0.60 else None)
            layers.append(_clean_layer(
                g="houppelande",
                slot="outer",
                dye=_pick(d_pool, rolls["outer_dye"]),
                fabric=_pick(f_pool, rolls["outer_fabric"]),
                len_="knee" if age < 50 else "floor",
                sleeve="wide",
                trim=h_trim,
                pattern="plain",
            ))
        else:
            c_len = "hip" if age < 35 else "knee"
            c_trim = "gilt_buttons" if rolls["body_trim"] < 0.50 else None
            layers.append(_clean_layer(
                g="cotehardie",
                slot="body",
                dye=body_dye,
                fabric=_pick(f_pool, rolls["body_fabric"]),
                len_=c_len,
                sleeve="tight",
                trim=c_trim,
                pattern="mi_parti" if is_mi_parti else "plain",
                dye2=body_dye2,
            ))
            # Mantle 30%
            if rolls["outer_choice"] < 0.30:
                layers.append(_clean_layer(
                    g="mantle",
                    slot="outer",
                    dye=_pick(d_pool, rolls["outer_dye"]),
                    fabric=_pick(f_pool, rolls["outer_fabric"]),
                    len_="calf",
                    trim="ermine" if royal else None,
                    pattern="plain",
                ))

        legs = {
            "g": "hose",
            "dye": _pick(d_pool, rolls["legs_dye"]),
            "fabric": "fine wool",
        }
        belt = {
            "g": "hip_belt",
            "dye": "cloth-of-gold" if royal else "azure",
            "fabric": "fine wool",
            "trim": "gilt_buttons" if rolls["belt_trim"] < 0.50 else None,
        }

        # Chaperon up/down 50% or bare
        if rolls["head_choice"] < 0.50:
            wear_state = "up" if rolls["head_wear"] < 0.50 else "down"
            head = {
                "g": "chaperon",
                "wear": wear_state,
                "dye": _pick(d_pool, rolls["head_dye"]),
                "fabric": "fine wool",
            }
        else:
            head = {"g": "bare"}

        feet = {
            "g": "shoes" if rolls["feet_choice"] < 0.50 else "boots",
            "dye": _pick(d_pool, rolls["feet_dye"]),
            "fabric": "fine wool",
        }

    # =========================================================================
    # RULE 5: Martial
    # =========================================================================
    elif station == "martial":
        # hauberk + jupon (heraldic dye tier 1-3 by is_noble) + hose + boots + hip_belt
        layers.append(_clean_layer(
            g="hauberk",
            slot="body",
            dye="undyed grey",
            fabric="mail",
            len_="knee",
            sleeve="tight",
            pattern="plain",
        ))

        d_pool = _filter_dyes(2, 3) if is_noble else _filter_dyes(1, 2)
        jupon_dye = _pick(d_pool, rolls["over_dye"])
        jupon_fab = "silk" if is_noble else "wool"
        jupon_pattern = "mi_parti" if rolls["over_pattern"] < 0.35 else "plain"
        jupon_dye2 = None
        if jupon_pattern == "mi_parti":
            other_dyes = [d for d in d_pool if d != jupon_dye] or d_pool
            jupon_dye2 = _pick(other_dyes, rolls["over_dye2"])

        jupon_trim = "gilt_buttons" if is_noble and rolls["over_trim"] < 0.50 else None

        layers.append(_clean_layer(
            g="jupon",
            slot="over",
            dye=jupon_dye,
            fabric=jupon_fab,
            len_="hip",
            trim=jupon_trim,
            pattern=jupon_pattern,
            dye2=jupon_dye2,
        ))

        legs = {
            "g": "hose",
            "dye": _pick(d_pool, rolls["legs_dye"]),
            "fabric": "wool",
        }
        belt = {
            "g": "hip_belt",
            "dye": "tawny",
            "fabric": "wool",
            "trim": "gilt_buttons" if is_noble else None,
        }
        feet = {
            "g": "boots",
            "dye": "black" if is_noble else "tawny",
            "fabric": "fine wool" if is_noble else "wool",
        }

        # Head bare or coif (portrait law keeps faces bare; no helms worn)
        if rolls["head_choice"] < 0.50:
            head = {"g": "coif", "dye": "bleached linen", "fabric": "linen"}
        else:
            head = {"g": "bare"}

    # =========================================================================
    # RULE 6: Officer
    # =========================================================================
    elif station == "officer":
        d_pool = _filter_dyes(1, 2)
        f_pool = ["fine wool", "wool"]

        livery_dye = _pick(d_pool, rolls["body_dye"])
        is_mi_parti = (rolls["body_pattern"] < 0.35)
        livery_dye2 = None
        if is_mi_parti:
            other_dyes = [d for d in d_pool if d != livery_dye] or d_pool
            livery_dye2 = _pick(other_dyes, rolls["body_dye2"])

        if not fem:
            # Cotehardie knee (men)
            layers.append(_clean_layer(
                g="cotehardie",
                slot="body",
                dye=livery_dye,
                fabric=_pick(f_pool, rolls["body_fabric"]),
                len_="knee",
                sleeve="tight",
                trim="gilt_buttons" if rolls["body_trim"] < 0.30 else None,
                pattern="mi_parti" if is_mi_parti else "plain",
                dye2=livery_dye2,
            ))
            legs = {
                "g": "hose",
                "dye": _pick(d_pool, rolls["legs_dye"]),
                "fabric": "wool",
            }
            belt = {"g": "waist_belt", "dye": "tawny", "fabric": "wool"}

            # Chaperon for men 60%
            if rolls["head_choice"] < 0.60:
                wear_state = "down" if rolls["head_wear"] < 0.50 else "up"
                head = {
                    "g": "chaperon",
                    "wear": wear_state,
                    "dye": livery_dye,
                    "fabric": "wool",
                }
            else:
                head = {"g": "bare"}

            feet = {
                "g": "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }
        else:
            # Kirtle + cotehardie (women)
            layers.append(_clean_layer(
                g="kirtle",
                slot="body",
                dye=livery_dye,
                fabric="wool",
                len_="floor",
                sleeve="tight",
                pattern="plain",
            ))
            layers.append(_clean_layer(
                g="cotehardie",
                slot="over",
                dye=livery_dye,
                fabric="fine wool",
                len_="floor",
                sleeve="tight",
                pattern="mi_parti" if is_mi_parti else "plain",
                dye2=livery_dye2,
            ))
            legs = None
            belt = {"g": "girdle", "dye": "tawny", "fabric": "wool"}
            head = {"g": "veil", "dye": "bleached linen", "fabric": "linen"}
            feet = {
                "g": "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }

    # =========================================================================
    # RULE 7: Merchant
    # =========================================================================
    elif station == "merchant":
        d_pool = _filter_dyes(1, 2)
        f_pool = ["wool", "fine wool"]
        m_dye = _pick(d_pool, rolls["body_dye"])
        m_fab = _pick(f_pool, rolls["body_fabric"])

        if not fem:
            # Cote or cotehardie (50/50), tier 1-2
            bg = "cotehardie" if rolls["body_choice"] < 0.50 else "cote"
            layers.append(_clean_layer(
                g=bg,
                slot="body",
                dye=m_dye,
                fabric=m_fab,
                len_="knee",
                sleeve="tight",
                pattern="plain",
            ))
            # Mantle 30%
            if rolls["outer_choice"] < 0.30:
                layers.append(_clean_layer(
                    g="mantle",
                    slot="outer",
                    dye=_pick(d_pool, rolls["outer_dye"]),
                    fabric=m_fab,
                    len_="calf",
                    pattern="plain",
                ))
            legs = {
                "g": "hose",
                "dye": _pick(d_pool, rolls["legs_dye"]),
                "fabric": "wool",
            }
            belt = {"g": "waist_belt", "dye": "tawny", "fabric": "wool"}

            # Chaperon 70% for men
            if rolls["head_choice"] < 0.70:
                wear_state = "up" if rolls["head_wear"] < 0.50 else "down"
                head = {
                    "g": "chaperon",
                    "wear": wear_state,
                    "dye": m_dye,
                    "fabric": "wool",
                }
            else:
                head = {"g": "bare"}

            feet = {
                "g": "boots" if rolls["feet_choice"] < 0.50 else "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }
        else:
            bg = "kirtle" if rolls["body_choice"] < 0.50 else "cote"
            layers.append(_clean_layer(
                g=bg,
                slot="body",
                dye=m_dye,
                fabric=m_fab,
                len_="floor",
                sleeve="tight",
                pattern="plain",
            ))
            if rolls["outer_choice"] < 0.30:
                layers.append(_clean_layer(
                    g="mantle",
                    slot="outer",
                    dye=_pick(d_pool, rolls["outer_dye"]),
                    fabric=m_fab,
                    len_="calf",
                    pattern="plain",
                ))
            legs = None
            belt = {"g": "girdle", "dye": "tawny", "fabric": "wool"}
            # Veil for women
            head = {"g": "veil", "dye": "bleached linen", "fabric": "linen"}
            feet = {
                "g": "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }

    # =========================================================================
    # RULE 8: Clergy
    # =========================================================================
    elif station == "clergy":
        # habit + cowl down + cord + sandals or shoes; dye undyed/black/russet by order (pick one per soul); scapular 50%
        order_dye = _pick(["black", "russet", "undyed grey", "undyed fawn"], rolls["clergy_order"])

        layers.append(_clean_layer(
            g="habit",
            slot="body",
            dye=order_dye,
            fabric="wool",
            len_="floor",
            sleeve="wide",
            pattern="plain",
        ))

        # Scapular 50%
        if rolls["over_choice"] < 0.50:
            layers.append(_clean_layer(
                g="scapular",
                slot="over",
                dye=order_dye,
                fabric="wool",
                len_="floor",
                pattern="plain",
            ))

        # Cowl down
        head = {
            "g": "cowl",
            "wear": "down",
            "dye": order_dye,
            "fabric": "wool",
        }

        belt = {"g": "cord", "dye": "undyed fawn", "fabric": "linen"}
        legs = None
        feet = {
            "g": "sandals" if rolls["feet_choice"] < 0.50 else "shoes",
            "dye": order_dye if rolls["feet_choice"] >= 0.50 else "tawny",
            "fabric": "wool" if rolls["feet_choice"] >= 0.50 else "linen",
        }
        # Hair tonsure for men enforced above in hair resolver

    # =========================================================================
    # RULE 9: Commoner / Servant
    # =========================================================================
    else:  # "commoner" or "servant"
        d_pool = _filter_dyes(0, 1)
        f_pool = ["wool", "linen"]
        c_dye = _pick(d_pool, rolls["body_dye"])
        c_fab = _pick(f_pool, rolls["body_fabric"])

        is_servant = (station == "servant")

        # Feet: shoes or bare (bare 10%)
        if rolls["feet_choice"] < 0.10:
            feet = {"g": "bare"}
        else:
            feet = {
                "g": "shoes",
                "dye": _pick(d_pool, rolls["feet_dye"]),
                "fabric": "wool",
            }

        if not fem:
            # Cote (men)
            layers.append(_clean_layer(
                g="cote",
                slot="body",
                dye=c_dye,
                fabric=c_fab,
                len_="knee",
                sleeve="tight",
                pattern="plain",
            ))
            legs = {
                "g": "hose",
                "dye": _pick(d_pool, rolls["legs_dye"]),
                "fabric": "wool",
            }
            belt = {"g": "waist_belt", "dye": "tawny", "fabric": "wool"}

            # Chaperon 50% for men, coif for servants
            if is_servant:
                head = {"g": "coif", "dye": "bleached linen", "fabric": "linen"}
            elif rolls["head_choice"] < 0.50:
                wear_state = "up" if rolls["head_wear"] < 0.50 else "down"
                head = {
                    "g": "chaperon",
                    "wear": wear_state,
                    "dye": c_dye,
                    "fabric": "wool",
                }
            else:
                head = {"g": "bare"}
        else:
            # Kirtle + apron 50% (women)
            layers.append(_clean_layer(
                g="kirtle",
                slot="body",
                dye=c_dye,
                fabric=c_fab,
                len_="floor",
                sleeve="tight",
                pattern="plain",
            ))
            if rolls["over_choice"] < 0.50:
                layers.append(_clean_layer(
                    g="apron",
                    slot="over",
                    dye="bleached linen" if rolls["over_dye"] < 0.50 else "undyed fawn",
                    fabric="linen",
                    len_="calf",
                    pattern="plain",
                ))

            legs = None
            belt = {"g": "waist_belt", "dye": "tawny", "fabric": "wool"}

            # Coif for servants, veil_wimple for women over 25, veil otherwise
            if is_servant:
                head = {"g": "coif", "dye": "bleached linen", "fabric": "linen"}
            elif age > 25:
                head = {"g": "veil_wimple", "dye": "bleached linen", "fabric": "linen"}
            else:
                head = {"g": "veil", "dye": "bleached linen", "fabric": "linen"}

    # =========================================================================
    # RULE 10: Royal overrides (outfit_store.is_royal): tier 3 only, ermine trim on outer
    # =========================================================================
    if royal:
        t3_dyes = _filter_dyes(3, 3)
        # Re-dye all layers to tier 3
        for idx, l in enumerate(layers):
            if l.get("dye") not in t3_dyes:
                l["dye"] = _pick(t3_dyes, rolls["body_dye" if idx == 0 else "outer_dye"])
            if l.get("dye2") and l["dye2"] not in t3_dyes:
                other_t3 = [d for d in t3_dyes if d != l["dye"]] or t3_dyes
                l["dye2"] = _pick(other_t3, rolls["body_dye2"])

        # Ermine trim on the outermost layer
        if layers:
            layers[-1]["trim"] = "ermine"

        # Force accessories to luxury dyes
        if legs:
            legs["dye"] = _pick(t3_dyes, rolls["legs_dye"])
        if feet and feet.get("g") != "bare":
            feet["dye"] = _pick(t3_dyes, rolls["feet_dye"])
        if belt:
            belt["dye"] = "cloth-of-gold"

    return {
        "v": 1,
        "station": station,
        "layers": layers,
        "head": head,
        "legs": legs,
        "feet": feet,
        "belt": belt,
        "hair": hair,
    }


# =============================================================================
# 4. DESCRIBE OUTFIT
# =============================================================================

def _indefinite_article(phrase: str) -> str:
    """Prefix a noun phrase with 'a' or 'an'."""
    if not phrase:
        return ""
    words = phrase.strip().split()
    first = words[0].lower()
    if first in ("a", "an", "the"):
        return phrase
    if first[0] in "aeiou":
        return f"an {phrase}"
    return f"a {phrase}"


def _format_garment_phrase(layer: dict[str, Any]) -> str:
    """Format a single garment layer dict into a descriptive noun phrase."""
    g = layer.get("g", "")
    dye = layer.get("dye", "")
    dye2 = layer.get("dye2")
    fabric = layer.get("fabric", "")
    pattern = layer.get("pattern", "plain")
    trim = layer.get("trim")
    sleeve = layer.get("sleeve")
    length = layer.get("len")

    name_map = {
        "kirtle": "kirtle",
        "cotehardie": "cotehardie",
        "cote": "cote",
        "habit": "habit",
        "hauberk": "hauberk",
        "swaddling": "swaddling",
        "surcoat_sideless": "sideless surcoat",
        "jupon": "jupon",
        "apron": "apron",
        "scapular": "scapular",
        "mantle": "mantle",
        "houppelande": "houppelande",
    }
    gname = name_map.get(g, g.replace("_", " "))

    len_str = f"{length}-length " if (length and g in ("cotehardie", "cote", "mantle", "houppelande")) else ""

    if pattern == "mi_parti" and dye2:
        colour_str = f"mi-parti {dye} and {dye2} "
    elif dye:
        colour_str = f"{dye} "
    else:
        colour_str = ""
    # Mail is not dyed, and the two linen-named tier-0 "dyes" name a CLOTH:
    # on wool they read "unbleached linen wool kirtle". Say the shade instead.
    if fabric == "mail":
        colour_str = ""
    elif fabric != "linen" and dye in ("bleached linen", "unbleached linen") and pattern != "mi_parti":
        colour_str = "bleached " if dye == "bleached linen" else "natural "

    if fabric == "mail":
        fabric_str = ""
        if gname == "hauberk":
            gname = "mail hauberk"
    elif fabric == "linen" and (dye.endswith("linen") or "linen" in colour_str):
        # Avoid redundant 'bleached linen linen'
        fabric_str = ""
    elif fabric:
        fabric_str = f"{fabric} "
    else:
        fabric_str = ""

    base = f"{len_str}{colour_str}{fabric_str}{gname}".strip()

    # Flowing accent string for sleeves and trim
    accent_str = ""
    if sleeve and trim:
        if trim in ("fur", "ermine", "vair"):
            accent_str = f"with {sleeve} sleeves, trimmed with {trim}"
        elif trim == "gilt_buttons":
            accent_str = f"with {sleeve} sleeves and gilt buttons"
        elif trim == "embroidered_hem":
            accent_str = f"with {sleeve} sleeves and an embroidered hem"
        else:
            accent_str = f"with {sleeve} sleeves and {trim}"
    elif sleeve:
        accent_str = f"with {sleeve} sleeves"
    elif trim:
        if trim in ("fur", "ermine", "vair"):
            accent_str = f"trimmed with {trim}"
        elif trim == "gilt_buttons":
            accent_str = "with gilt buttons"
        elif trim == "embroidered_hem":
            accent_str = "with an embroidered hem"
        else:
            accent_str = f"trimmed with {trim}"

    if accent_str:
        return f"{base} {accent_str}"
    return base


def describe_outfit(values: dict[str, Any]) -> str:
    """Generate ONE plain English noun-phrase sentence for a character's attire.

    Derived purely from structured values without invented details or hardcoded strings.
    """
    layers = values.get("layers") or []
    head = values.get("head") or {}
    legs = values.get("legs")
    feet = values.get("feet") or {}
    belt = values.get("belt")
    hair = values.get("hair", "")

    # Infants special case
    if hair == "infant" or any(l.get("g") == "swaddling" for l in layers):
        return "Bleached linen swaddling bands, with a linen coif, and barefoot."

    body_l = next((l for l in layers if l.get("slot") == "body"), None)
    over_l = next((l for l in layers if l.get("slot") == "over"), None)
    outer_l = next((l for l in layers if l.get("slot") == "outer"), None)

    # Compose torso description
    if over_l and body_l:
        main_torso = f"{_indefinite_article(_format_garment_phrase(over_l))} over {_indefinite_article(_format_garment_phrase(body_l))}"
    elif outer_l and body_l and outer_l.get("g") == "houppelande":
        main_torso = f"{_indefinite_article(_format_garment_phrase(outer_l))} over {_indefinite_article(_format_garment_phrase(body_l))}"
        outer_l = None  # consumed into main_torso
    elif body_l:
        main_torso = _indefinite_article(_format_garment_phrase(body_l))
    elif outer_l:
        main_torso = _indefinite_article(_format_garment_phrase(outer_l))
        outer_l = None
    else:
        main_torso = "Simple attire"

    # Supplementary clauses
    extras: list[str] = []

    if outer_l:
        extras.append(_indefinite_article(_format_garment_phrase(outer_l)))

    if legs and legs.get("g") == "hose":
        l_fab = legs.get("fabric") or "wool"
        l_dye = legs.get("dye")
        extras.append(f"{l_dye} {l_fab} hose" if l_dye else f"{l_fab} hose")

    if belt:
        bg = belt.get("g")
        if bg == "cord":
            extras.append("a knotted cord at the waist")
        elif bg == "hip_belt":
            extras.append("a low hip-belt")
        elif bg == "girdle":
            extras.append("a girdle")
        elif bg == "waist_belt":
            extras.append("a waist-belt")
        else:
            extras.append(f"a {bg.replace('_', ' ')}")

    # Headwear and hair
    hg = head.get("g", "bare")
    if hg == "bare":
        hair_phrases = {
            "tonsure": "a tonsured head",
            "rolled_bob": "bareheaded with hair in a rolled bob",
            "cropped": "bareheaded with cropped hair",
            "shorn": "bareheaded with shorn hair",
            "braids_coiled": "bareheaded with coiled braids",
            "long_loose": "bareheaded with long loose hair",
        }
        extras.append(hair_phrases.get(hair, "bareheaded"))
    elif hg == "chaperon":
        wear = head.get("wear", "down")
        h_fab = head.get("fabric") or "wool"
        extras.append(f"a {h_fab} chaperon worn {wear}")
    elif hg == "cowl":
        wear = head.get("wear", "down")
        extras.append(f"a cowl worn {wear}")
        if hair == "tonsure":
            extras.append("a tonsure")
    elif hg == "veil_wimple":
        h_fab = head.get("fabric") or "linen"
        extras.append(f"a {h_fab} veil and wimple")
    elif hg == "veil":
        h_fab = head.get("fabric") or "linen"
        extras.append(f"a {h_fab} veil")
    elif hg == "barbette_fillet":
        extras.append("a barbette and fillet")
    elif hg == "coif":
        h_fab = head.get("fabric") or "linen"
        extras.append(f"a {h_fab} coif")

    # Footwear
    fg = feet.get("g", "shoes")
    if fg == "bare":
        extras.append("barefoot")
    elif fg == "sandals":
        extras.append("sandals")
    elif fg == "boots":
        extras.append("boots")
    elif fg == "shoes":
        f_dye = feet.get("dye")
        # Shoes are leather: a cloth dye name ("bleached linen shoes") is wrong on them.
        leather = f_dye and not f_dye.endswith("linen") and not f_dye.startswith("undyed")
        extras.append(f"{f_dye} leather shoes" if leather else "leather shoes")

    if not extras:
        sentence = main_torso
    elif len(extras) == 1:
        sentence = f"{main_torso}, with {extras[0]}"
    else:
        sentence = f"{main_torso}, with {', '.join(extras[:-1])}, and {extras[-1]}"

    # Capitalize first letter and end with period
    sentence = sentence[0].upper() + sentence[1:]
    if not sentence.endswith("."):
        sentence += "."
    return sentence


# =============================================================================
# 5. SYNTHETIC SOULS AND DEMO RUNNER
# =============================================================================

# 12 synthetic souls covering every station, both sexes, an infant, a child, an elderly noble
SYNTHETIC_SOULS: list[dict[str, Any]] = [
    # 1. Elderly noble man (age 62) - covers: noble, elderly noble, male
    {
        "id": "soul_01_elderly_noble_man",
        "gender": "Male",
        "age": 62.0,
        "is_noble": True,
        "roles": ["lord"],
        "titles": ["baron"],
        "gold": 750,
        "physique": {"hair_length": "collar"},
    },
    # 2. Young noble woman (age 18, maiden) - covers: noble, female, young noble
    {
        "id": "soul_02_young_noble_woman",
        "gender": "Female",
        "age": 18.0,
        "is_noble": True,
        "roles": ["lady"],
        "titles": ["lady"],
        "gold": 400,
        "physique": {"hair_length": "waist"},
    },
    # 3. Royal sovereign (king, royal overrides) - covers: noble, royal, male
    {
        "id": "soul_03_royal_king",
        "gender": "Male",
        "age": 42.0,
        "is_noble": True,
        "roles": ["king"],
        "titles": ["king"],
        "gold": 4000,
        "physique": {"hair_length": "shoulder"},
    },
    # 4. Household civil officer (steward) - covers: officer, male
    {
        "id": "soul_04_officer_steward",
        "gender": "Male",
        "age": 46.0,
        "is_noble": False,
        "roles": ["steward"],
        "gold": 160,
        "physique": {"hair_length": "collar"},
    },
    # 5. Household civil officer (keeper woman) - covers: officer, female
    {
        "id": "soul_05_officer_keeper",
        "gender": "Female",
        "age": 33.0,
        "is_noble": False,
        "roles": ["keeper"],
        "gold": 85,
        "physique": {"hair_length": "shoulder"},
    },
    # 6. Martial knight (knight / marshal) - covers: martial, male
    {
        "id": "soul_06_martial_knight",
        "gender": "Male",
        "age": 29.0,
        "is_noble": True,
        "roles": ["marshal", "knight"],
        "gold": 300,
        "physique": {"hair_length": "cropped"},
    },
    # 7. Merchant man - covers: merchant, male
    {
        "id": "soul_07_merchant_man",
        "gender": "Male",
        "age": 51.0,
        "is_noble": False,
        "roles": ["merchant", "trader"],
        "gold": 650,
        "physique": {"hair_length": "collar"},
    },
    # 8. Monastic clergy (monk) - covers: clergy, male
    {
        "id": "soul_08_clergy_monk",
        "gender": "Male",
        "age": 35.0,
        "is_noble": False,
        "roles": ["monk", "priest"],
        "religion_id": "rel_catholic",
        "physique": {},
    },
    # 9. Household servant (maid) - covers: servant, female
    {
        "id": "soul_09_servant_maid",
        "gender": "Female",
        "age": 23.0,
        "is_noble": False,
        "roles": ["maid", "servant"],
        "gold": 8,
        "physique": {"hair_length": "long"},
    },
    # 10. Commoner craftsman - covers: commoner, male
    {
        "id": "soul_10_commoner_man",
        "gender": "Male",
        "age": 28.0,
        "is_noble": False,
        "roles": ["blacksmith"],
        "gold": 12,
        "physique": {"hair_length": "collar"},
    },
    # 11. Child (noble boy, age 7) - covers: child, male
    {
        "id": "soul_11_child_boy",
        "gender": "Male",
        "age": 7.0,
        "is_noble": True,
        "roles": [],
        "titles": ["page"],
        "gold": 25,
        "physique": {"hair_length": "collar"},
    },
    # 12. Infant (girl, age 0.8) - covers: infant, female
    {
        "id": "soul_12_infant_girl",
        "gender": "Female",
        "age": 0.8,
        "is_noble": False,
        "roles": [],
        "gold": 0,
        "physique": {},
    },
]


if __name__ == "__main__":
    print("================================================================================")
    print("PROJECT SOVEREIGN - OUTFIT VALUES SPIKE (14TH-CENTURY WARDROBE)")
    print("================================================================================\n")

    for i, soul in enumerate(SYNTHETIC_SOULS, 1):
        # First roll
        outfit1 = roll_outfit(soul)
        sentence1 = describe_outfit(outfit1)

        # Second roll to verify determinism
        outfit2 = roll_outfit(soul)
        sentence2 = describe_outfit(outfit2)

        assert outfit1 == outfit2, f"Determinism assertion failed for {soul['id']} (JSON values mismatch)"
        assert sentence1 == sentence2, f"Determinism assertion failed for {soul['id']} (Sentence mismatch)"

        print(f"[{i:02d}/12] SOUL: {soul['id']} (Station: {outfit1['station']}, Age: {soul['age']}, Gender: {soul['gender']})")
        print("DESCRIPTION:")
        print(f"  {sentence1}")
        print("VALUES JSON:")
        print(json.dumps(outfit1, indent=2))
        print("-" * 80 + "\n")

    print("ALL 12 SOULS ROLLED SUCCESSFULLY AND DETERMINISM ASSERTIONS PASSED.")
