"""
Wizard-facing world-generation parameters and option catalogues.

Single source of truth for everything the New Game wizard offers and for the
WorldGenParams object the generation pipeline consumes. The wizard UI never
hardcodes these lists — it reads them via GET /api/wizard/options, which is
served from this module + traits.json.

WorldGenParams.defaults() reproduces today's world exactly (Count of
Oakhaven, age 25, male, random names) so `run_generation.bat` with no params
keeps behaving as it always has.
"""
import json
import os
from dataclasses import dataclass, field, asdict

from db.placeholder_generator import MALE_NAMES, FEMALE_NAMES, PEASANT_SURNAMES
from db import religion_catalog
from db import kin_ages
from db import physique

_DB_DIR = os.path.dirname(os.path.abspath(__file__))

# Noble house names (canonical copy — population_engine imports from here).
DYNASTIES = ["de Lacy", "de Percy", "de Montfort", "of Wessex", "MacAlpin",
             "de Normandie", "Sverker", "of Gwynedd", "de Hauteville",
             "de Warenne", "fitz Osbern", "de Clare", "of Mercia", "of Northumbria",
             "Haraldsson", "ap Gruffydd", "de Bohun", "MacDuff", "de Mowbray",
             "of Deheubarth", "Estridsen", "de Beaumont", "fitz Alan", "of Dublin",
             "de Ferrers", "Ynglinga", "of Powys", "de Vere", "MacHeth"]

# Thin re-export: religion_catalog.py is the single source of truth for the
# faiths. This keeps the legacy five-column row shape every existing consumer
# (Realm seeding, generate_court, ReligionNode injection) was written against.
RELIGIONS = religion_catalog.world_religions()

# Gendered display styles per title tier (canonical copy — generate_rulers
# imports from here).
TIER_STYLE = {
    "King": ("King", "Queen"),
    "Duke": ("Duke", "Duchess"),
    "Count": ("Count", "Countess"),
}

RULER_TIERS = [
    {"id": "Count", "male_title": "Count", "female_title": "Countess",
     "description": "A single county, sworn to a duke. The classic start."},
    {"id": "Duke", "male_title": "Duke", "female_title": "Duchess",
     "description": "A duchy of several counties, sworn to a king. Vassals of your own."},
    {"id": "King", "male_title": "King", "female_title": "Queen",
     "description": "A kingdom, beholden to no one. The court answers to you."},
]

# Presets shape parents, siblings and children; a LIVING SPOUSE always
# follows the marital-status choice (widowed_with_heir forces "widowed").
FAMILY_PRESETS = [
    {"id": "random", "label": "Roll of Fate",
     "description": "Let fate decide your kin — parents, siblings and children as the dice fall."},
    {"id": "both_parents_alive", "label": "Full Hearth",
     "description": "Both parents living, with siblings possible."},
    {"id": "orphan", "label": "Orphan",
     "description": "No living parents or siblings. You inherited young."},
    {"id": "widowed_with_heir", "label": "Widowed, With Heir",
     "description": "Your spouse is gone, but at least one child survives."},
    {"id": "large_family", "label": "Large Family",
     "description": "Parents, several siblings and a bustling nursery — a crowded keep."},
    {"id": "custom", "label": "Forge Your Own",
     "description": "Choose exactly who lives: father, mother, brothers, sisters, children."},
]

# Knob ranges for the "custom" family preset. "concubines" is LEGACY here —
# the consort step owns it now (HOUSEHOLD_LIMITS below); the key stays so old
# requests still get their range check, and validate() folds the count over.
FAMILY_CUSTOM_LIMITS = {"brothers": (0, 4), "sisters": (0, 4), "children": (0, 5),
                        "concubines": (0, 3)}

# The consort step's household: further wives past the first, and concubines.
# These are the hard ranges; the FAITH's doctrine narrows them in validate().
HOUSEHOLD_LIMITS = {"extra_wives": (0, 7), "concubines": (0, 4)}

SEXUALITIES = [
    {"id": "random", "label": "Roll of Fate"},
    {"id": "Heterosexual", "label": "Heterosexual"},
    {"id": "Bisexual", "label": "Bisexual"},
    {"id": "Homosexual", "label": "Homosexual"},
    {"id": "Asexual", "label": "Asexual"},
]

MAX_PICKED_PHYSICAL = 2
MAX_PICKED_HIDDEN = 2
MAX_BACKSTORY_LEN = 300

MARITAL_STATUSES = [
    {"id": "random", "label": "Roll of Fate"},
    {"id": "single", "label": "Unwed"},
    {"id": "married", "label": "Married"},
    {"id": "widowed", "label": "Widowed"},
]

WEALTH_LEVELS = [
    {"id": "poor", "label": "Poor", "multiplier": 0.5,
     "description": "Lean coffers and a thin levy."},
    {"id": "modest", "label": "Modest", "multiplier": 1.0,
     "description": "The ordinary means of your station."},
    {"id": "prosperous", "label": "Prosperous", "multiplier": 1.6,
     "description": "Full granaries and ready silver."},
    {"id": "rich", "label": "Rich", "multiplier": 2.5,
     "description": "Wealth that makes neighbours attentive."},
]

# HOW MUCH THE REALM HAS TO CONFESS. `rate` is the chance that any soul of
# sixteen or over is dealt a hidden scandalous trait — generator.py step 4b,
# a flat 0.15 before this dial existed, which is why "ordinary" is 0.15 and
# is the default: a wizard that is never touched forges exactly the world it
# always did.
#
# THIS MOVES THE OVERALL RATE AND NOTHING ELSE. It does not touch Against
# Nature, which has its own roll (generator.roll_against_nature: 35% of the
# Homosexual and Bisexual souls of sixteen or over, drama arcs round 6) and is
# not in the general draw's pool, so a lurid realm gets more of every OTHER
# scandal in the same proportions rather than a different mix. Nor does it touch the step-4 personality
# condition roll — ADHD, Autism and Schizoid are not scandals, and a lurid
# realm has no business holding more neurodivergent souls.
SCANDAL_LEVELS = [
    {"id": "sleepy", "label": "Sleepy", "rate": 0.05,
     "description": "A quiet realm. A scandal is a thing people remember."},
    {"id": "ordinary", "label": "Ordinary", "rate": 0.15,
     "description": "The ordinary run of human frailty."},
    {"id": "lurid", "label": "Lurid", "rate": 0.30,
     "description": "Half the hall has something to hide."},
]

# Placeholder for a future epic: regional naming + aesthetics. Only "default"
# affects anything today; the rest are visible-but-disabled in the wizard.
COUNTRY_STYLES = [
    {"id": "default", "label": "Default", "enabled": True},
    {"id": "england", "label": "England", "enabled": False},
    {"id": "wales", "label": "Wales", "enabled": False},
    {"id": "ireland", "label": "Ireland", "enabled": False},
    {"id": "france", "label": "France", "enabled": False},
    {"id": "norway", "label": "Norway", "enabled": False},
]

DEFAULT_MAP = {"width": 1600, "height": 900,
               "num_counties": 100, "num_duchies": 10, "num_kingdoms": 2}

MAP_LIMITS = {"num_counties": (20, 300), "num_duchies": (2, 30), "num_kingdoms": (1, 5)}

MAX_PICKED_TRAITS = 4

# Suggested castle/capital names for the wizard's dice button.
CASTLE_NAMES = [
    "Oakhaven", "Greyrock", "Thornmoor", "Ravenshold", "Blackmere", "Ashford",
    "Winterfen", "Stagcross", "Elderbrook", "Hartsvale", "Duskmere", "Cinderfall",
    "Wolfden", "Bramblegate", "Stonehollow", "Fenwick", "Highcliff", "Mistral",
    "Frosthold", "Ironmere", "Ravenscar", "Thornwood", "Oldcastle", "Marshgate",
    "Stormhold", "Elmwood", "Ferncross", "Willowmere", "Northwatch", "Greenhollow",
    "Redfern", "Amberfield", "Hollowmere", "Wyndmere", "Blackthorn", "Ashencrag",
    "Foxhollow", "Briarcliff", "Deepford", "Hawksmoor", "Silvermere", "Coldharbour",
    "Westmarch", "Larkhold", "Barrowmere", "Thistledown", "Rookswood", "Greymantle",
    "Dunmoor", "Everfell", "Whitecliff", "Yarrowmere", "Crowsnest", "Netherby",
    "Sedgemoor", "Oxenford", "Harrowgate", "Kingsmere", "Windermere", "Coldfell",
    "Blackwater", "Farrowdale", "Grimstead", "Holloway", "Merecombe", "Wraithmoor",
]


def load_traits():
    with open(os.path.join(_DB_DIR, "traits.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def pickable_traits():
    """Traits the wizard offers: visible personality groups + independents."""
    t = load_traits()["visible_personality"]
    return {"groups": t["mutually_exclusive_groups"], "independent": t["independent"]}


def pickable_physical():
    """Appearance the wizard offers: the physical groups + independents."""
    t = load_traits()["physical"]
    return {"groups": t["mutually_exclusive_groups"], "independent": t["independent"]}


def pickable_hidden():
    """Dark secrets the wizard offers BEHIND A TOGGLE — choosing them spoils
    the mystery, so the default remains a fate roll. (Hidden personality
    conditions stay rolled: they are diagnoses, not choices.)"""
    t = load_traits()["hidden"]
    return {"groups": [], "independent": t["independent"]}


# ---------------------------------------------------------------------------
# params
# ---------------------------------------------------------------------------

@dataclass
class MapParams:
    width: int = DEFAULT_MAP["width"]
    height: int = DEFAULT_MAP["height"]
    num_counties: int = DEFAULT_MAP["num_counties"]
    num_duchies: int = DEFAULT_MAP["num_duchies"]
    num_kingdoms: int = DEFAULT_MAP["num_kingdoms"]


@dataclass
class PlayerParams:
    first_name: str = ""            # empty -> random draw from the name pool
    dynasty: str = ""               # empty -> "of {capital_name}"
    age: int = 25
    gender: str = "Male"
    marital_status: str = "random"
    religion_id: str = "rel_catholic"
    # A faith kept in SECRET under the public one ("" = none). P6: atheism only
    # (religion_catalog.SECRET_FAITH_CHOICES); stamped as SECRETLY_FOLLOWS.
    secret_religion_id: str = ""
    family_preset: str = "random"
    # Used only when family_preset == "custom":
    # {father: bool, mother: bool, brothers: int, sisters: int, children: int,
    #  twin: "none"|"brother"|"sister" — an extra sibling born with you,
    #  father_age / mother_age: int|None, brother_ages / sister_ages /
    #  child_ages: [int|None] one per soul — kin ages, None = rolled;
    #  child_parents: [None|"spouse"|"wife:K"|"concubine:K"|"lover"] one
    #  per child — who each child is by, None = fate;
    #  lover_child_known: None|"public"|"secret";
    #  the law is db/kin_ages.py}
    family_custom: dict = field(default_factory=dict)
    traits: list = field(default_factory=list)   # empty -> random roll
    physical_traits: list = field(default_factory=list)  # empty -> random roll
    hidden_traits: list = field(default_factory=list)    # empty -> random roll
    # BF 12-02: the wizard's "None" in Buried truths — no secret at all (no
    # hidden trait, no enrichment secret). Refused alongside picked secrets.
    no_secrets: bool = False
    sexuality: str = "random"
    # Free text whispered to the chroniclers: steers the LLM enrichment of
    # the player's secret, goals and turn-0 memories. Empty = pure dice.
    backstory: str = ""
    # Used only when marital_status == "married": {first_name: str, age: int}.
    # Empty = the spouse is rolled as always.
    spouse: dict = field(default_factory=dict)
    # {extra_wives: int, concubines: int} — the consort step; doctrine-gated
    # in validate(). Plus wife_ages / concubine_ages: [int|None], one per
    # soul (kin ages, None = rolled).
    household: dict = field(default_factory=dict)
    # The liege's faith — his court and the realm's state religion follow it.
    # (A King-tier player IS the realm; their own faith rules the court.)
    realm_religion_id: str = "rel_norse"
    ruler_tier: str = "Count"
    starting_wealth: str = "modest"
    capital_name: str = "Oakhaven"
    country_style: str = "default"
    # How much the realm has to confess — see SCANDAL_LEVELS. "ordinary" is
    # the 0.15 the forge has always used, so an untouched wizard is unchanged.
    scandal_level: str = "ordinary"
    # The lord's romantic past at the forge (the Tastes page, "Past loves"):
    # "fate" = the Annals may deal an ex or a one-night stand, as for anyone;
    # "lovers" = as fate, and the lord starts with at least one live lover
    # (force_player_lover, best fit; never kin or a concubine);
    # "none" = no romantic past is forged and no live starting lover (a
    # lover's child the wizard asked for, or a chosen two-way secret, still
    # has its partner); the player writes it in play.
    romantic_past: str = "fate"
    # The Appearance step (appearance epic): {field: value} over
    # physique.AXES — height in whole cm, 'random' / absent = rolled. Applied
    # to his sheet right after the re-roll (physique.apply_picks). Empty =
    # today's lord exactly.
    appearance: dict = field(default_factory=dict)
    # The lord's tastes (appearance M5): {body_type?, hair?, age_min?,
    # age_max?} — see physique.BODY_TYPES / HAIR_TASTES. 'any' / absent =
    # today's lover picks exactly.
    tastes: dict = field(default_factory=dict)


@dataclass
class WorldGenParams:
    world_name: str = "Oakhaven"
    seed: int = None
    map: MapParams = field(default_factory=MapParams)
    player: PlayerParams = field(default_factory=PlayerParams)
    enrich: bool = True
    # Painted faces for the souls the player meets (portrait_engine). Costs the
    # GPU: the image model and the dialogue model cannot share the card, so they
    # take turns while the lord sleeps. Off = the initials circle, and no cost.
    portraits: bool = True
    # Kin married off at the start: the noble-matches doctor weds the lord's
    # and the liege's grown siblings and children into other houses at first
    # boot. Off = every chosen kin stays single and at home.
    kin_marriages: bool = True
    # How the geography painter spreads the faiths across the map.
    world_faith_mix: str = "historical"

    @staticmethod
    def defaults():
        return WorldGenParams()

    @staticmethod
    def from_json(data):
        """Build params from a wizard payload dict. Raises ValueError with a
        human-readable message on the first violation."""
        p = WorldGenParams()
        p.world_name = str(data.get("world_name", p.world_name)).strip()
        seed = data.get("seed", None)
        p.seed = int(seed) if seed not in (None, "") else None
        for k, v in (data.get("map") or {}).items():
            if hasattr(p.map, k):
                setattr(p.map, k, int(v))
        pl = data.get("player") or {}
        for k in ("first_name", "dynasty", "marital_status", "religion_id",
                  "family_preset", "ruler_tier", "starting_wealth",
                  "capital_name", "country_style", "sexuality", "backstory",
                  "realm_religion_id", "scandal_level", "romantic_past",
                  "secret_religion_id"):
            if k in pl and pl[k] is not None:
                setattr(p.player, k, str(pl[k]).strip())
        if "gender" in pl:
            p.player.gender = str(pl["gender"]).strip().capitalize()
        if "age" in pl:
            p.player.age = int(pl["age"])
        if "traits" in pl and pl["traits"]:
            p.player.traits = [str(t) for t in pl["traits"]]
        if "physical_traits" in pl and pl["physical_traits"]:
            p.player.physical_traits = [str(t) for t in pl["physical_traits"]]
        if "hidden_traits" in pl and pl["hidden_traits"]:
            p.player.hidden_traits = [str(t) for t in pl["hidden_traits"]]
        if "no_secrets" in pl:
            p.player.no_secrets = bool(pl["no_secrets"])
        if isinstance(pl.get("family_custom"), dict):
            p.player.family_custom = pl["family_custom"]
        if isinstance(pl.get("spouse"), dict):
            p.player.spouse = pl["spouse"]
        if isinstance(pl.get("household"), dict):
            p.player.household = pl["household"]
        # Copied BY NAME, like every key here (review decision 4): a key left
        # off this list never reaches validate() or the forge.
        if isinstance(pl.get("appearance"), dict):
            p.player.appearance = pl["appearance"]
        if isinstance(pl.get("tastes"), dict):
            p.player.tastes = pl["tastes"]
        if "enrich" in data:
            p.enrich = bool(data["enrich"])
        if "portraits" in data:
            p.portraits = bool(data["portraits"])
        if "kin_marriages" in data:
            p.kin_marriages = bool(data["kin_marriages"])
        if "world_faith_mix" in data and data["world_faith_mix"]:
            p.world_faith_mix = str(data["world_faith_mix"]).strip()
        # Legacy religion ids resolve forward (rel_pagan -> rel_norse) so old
        # saved params keep loading and regenerate against the live catalog.
        p.player.religion_id = religion_catalog.ALIASES.get(
            p.player.religion_id, p.player.religion_id)
        if p.player.realm_religion_id != "random":
            p.player.realm_religion_id = religion_catalog.ALIASES.get(
                p.player.realm_religion_id, p.player.realm_religion_id)
        p.validate()
        return p

    def validate(self):
        def fail(msg):
            raise ValueError(msg)

        if not self.world_name or len(self.world_name) > 40:
            fail("World name must be 1-40 characters.")
        for k, (lo, hi) in MAP_LIMITS.items():
            v = getattr(self.map, k)
            if not (lo <= v <= hi):
                fail(f"map.{k} must be between {lo} and {hi}.")
        pl = self.player
        if pl.first_name and len(pl.first_name) > 30:
            fail("First name must be at most 30 characters.")
        if len(pl.dynasty) > 40:
            fail("Dynasty name must be at most 40 characters.")
        if not pl.capital_name or len(pl.capital_name) > 40:
            fail("Capital name must be 1-40 characters.")
        # The lord may be wed at the forge ("random" included), so the lord's
        # floor is the romance floor (db/ages.ROMANCE_MIN: 18 in the API edition).
        _p_min = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
        if not (_p_min <= pl.age <= 70):
            fail(f"Age must be between {_p_min} and 70.")
        if pl.gender not in ("Male", "Female"):
            fail("Gender must be Male or Female.")
        if pl.marital_status not in {m["id"] for m in MARITAL_STATUSES}:
            fail(f"Unknown marital status '{pl.marital_status}'.")
        if religion_catalog.ALIASES.get(pl.religion_id, pl.religion_id) \
                not in religion_catalog.choosable_ids():
            fail(f"Unknown religion '{pl.religion_id}'.")
        if pl.secret_religion_id:
            if pl.secret_religion_id not in religion_catalog.choosable_secret_ids():
                fail(f"Unknown secret faith '{pl.secret_religion_id}'.")
            if religion_catalog.ALIASES.get(pl.religion_id, pl.religion_id) \
                    == pl.secret_religion_id:
                fail("Your secret faith must differ from your public one.")
        if pl.family_preset not in {f["id"] for f in FAMILY_PRESETS}:
            fail(f"Unknown family preset '{pl.family_preset}'.")
        if pl.ruler_tier not in TIER_STYLE:
            fail(f"Unknown ruler tier '{pl.ruler_tier}'.")
        if pl.starting_wealth not in {w["id"] for w in WEALTH_LEVELS}:
            fail(f"Unknown wealth level '{pl.starting_wealth}'.")
        if pl.romantic_past not in ("fate", "lovers", "none"):
            fail(f"Unknown romantic past '{pl.romantic_past}'.")
        if pl.scandal_level not in {s["id"] for s in SCANDAL_LEVELS}:
            fail(f"Unknown scandal level '{pl.scandal_level}'.")
        enabled_styles = {c["id"] for c in COUNTRY_STYLES if c["enabled"]}
        if pl.country_style not in enabled_styles:
            fail(f"Country style '{pl.country_style}' is not available yet.")
        if pl.sexuality not in {s["id"] for s in SEXUALITIES}:
            fail(f"Unknown sexuality '{pl.sexuality}'.")
        if len(pl.backstory) > MAX_BACKSTORY_LEN:
            fail(f"The backstory must fit {MAX_BACKSTORY_LEN} characters.")
        if pl.realm_religion_id != "random" and \
                religion_catalog.ALIASES.get(pl.realm_religion_id, pl.realm_religion_id) \
                not in religion_catalog.choosable_ids():
            fail(f"Unknown realm faith '{pl.realm_religion_id}'.")
        if self.world_faith_mix not in {m["id"] for m in religion_catalog.WORLD_FAITH_MIXES}:
            fail(f"Unknown world faith mix '{self.world_faith_mix}'.")
        if pl.spouse:
            clean_spouse = {}
            name = str(pl.spouse.get("first_name", "")).strip()
            if len(name) > 30:
                fail("The spouse's name must be at most 30 characters.")
            if name:
                clean_spouse["first_name"] = name
            if pl.spouse.get("age") not in (None, ""):
                try:
                    s_age = int(pl.spouse["age"])
                except (TypeError, ValueError):
                    fail("The spouse's age must be a number.")
                _s_min = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
                if not (_s_min <= s_age <= 70):
                    fail(f"The spouse's age must be between {_s_min} and 70.")
                clean_spouse["age"] = s_age
            pl.spouse = clean_spouse
        # The household: further wives and concubines, gated by the PLAYER's
        # own faith (every doctrine consumer reads the soul's religion_id,
        # never the realm's).
        household = dict(pl.household or {})
        if not household and pl.family_preset == "custom":
            # Legacy fold: the old kin-builder kept its concubine count in
            # family_custom. A returned draft from before the consort step
            # still carries it there.
            try:
                legacy = int((pl.family_custom or {}).get("concubines", 0) or 0)
            except (TypeError, ValueError):
                legacy = 0
            if legacy > 0:
                household["concubines"] = legacy
        clean_house = {}
        for k, (lo, hi) in HOUSEHOLD_LIMITS.items():
            try:
                v = int(household.get(k, 0) or 0)
            except (TypeError, ValueError):
                fail(f"household.{k} must be a number.")
            if not (lo <= v <= hi):
                fail(f"household.{k} must be between {lo} and {hi}.")
            clean_house[k] = v
        # The household's chosen ages (kin ages, 2026-09-28): one per further
        # wife and per concubine, None = fate rolls it. Copied through the
        # clean dict BY NAME — this dict is rebuilt from a whitelist, so a key
        # not carried here is silently lost before the forge ever sees it.
        clean_house["wife_ages"] = self._clean_ages(
            household.get("wife_ages"), clean_house["extra_wives"], "household.wife_ages")
        clean_house["concubine_ages"] = self._clean_ages(
            household.get("concubine_ages"), clean_house["concubines"],
            "household.concubine_ages")
        mtype = religion_catalog.doctrine(pl.religion_id, "marriage_type", "monogamy")
        wives_max = {"monogamy": 1, "polygyny_4": 4,
                     "polygyny_unlimited": 8}.get(mtype, 1)
        if clean_house["extra_wives"] > wives_max - 1:
            fail("Your faith allows but one wife." if wives_max == 1
                 else f"Your faith allows at most {wives_max} wives.")
        if clean_house["extra_wives"] > 0 and pl.marital_status != "married":
            fail("Further wives need a marriage.")
        cap = religion_catalog.doctrine(pl.religion_id, "concubine_cap", 0) or 0
        if clean_house["concubines"] > cap:
            fail("That faith keeps no concubines." if cap <= 0
                 else f"Your faith allows at most {cap} concubines.")
        pl.household = clean_house
        if pl.traits:
            self._validate_picks(pl.traits, pickable_traits(), MAX_PICKED_TRAITS, "trait")
        if pl.physical_traits:
            self._validate_picks(pl.physical_traits, pickable_physical(),
                                 MAX_PICKED_PHYSICAL, "appearance trait")
        if pl.no_secrets and pl.hidden_traits:
            fail("'None' cannot be chosen alongside picked secrets.")
        if pl.hidden_traits:
            self._validate_picks(pl.hidden_traits, pickable_hidden(),
                                 MAX_PICKED_HIDDEN, "secret")
        if pl.family_preset == "custom":
            fc = pl.family_custom or {}
            clean = {"father": bool(fc.get("father", True)),
                     "mother": bool(fc.get("mother", True))}
            for k, (lo, hi) in FAMILY_CUSTOM_LIMITS.items():
                try:
                    v = int(fc.get(k, 0))
                except (TypeError, ValueError):
                    fail(f"family_custom.{k} must be a number.")
                if not (lo <= v <= hi):
                    fail(f"family_custom.{k} must be between {lo} and {hi}.")
                clean[k] = v
            # (No concubine doctrine clamp here any more — concubines moved to
            # pl.household, which validates and folds the legacy value above.
            # The key stays in FAMILY_CUSTOM_LIMITS so old requests still get
            # their range check.)
            twin = str(fc.get("twin") or "none").strip().lower()
            if twin not in ("none", "brother", "sister"):
                fail("family_custom.twin must be none, brother or sister.")
            clean["twin"] = twin
            # Kin ages (2026-09-28): the parents' ages and one age per brother,
            # sister and child, None = fate rolls it. Carried through BY NAME
            # (the whitelist above drops anything it does not copy), each list
            # trimmed or padded to its count.
            for k in ("father_age", "mother_age"):
                clean[k] = self._clean_age(fc.get(k), f"family_custom.{k}")
            for k, count_key in (("brother_ages", "brothers"),
                                 ("sister_ages", "sisters"),
                                 ("child_ages", "children")):
                clean[k] = self._clean_ages(fc.get(k), clean[count_key],
                                            f"family_custom.{k}")
            # WHO EACH CHILD IS BY (the wizard book, 2026-09-29, E1): one
            # entry per child — None (fate) | "spouse" | "wife:K" |
            # "concubine:K" | "lover" — and whether the lover's child is
            # known. Carried BY NAME like the ages above (this dict is a
            # whitelist). Only the shape is checked here; kin_ages.check()
            # below holds every named woman against the CLEANED household
            # counts (after the faith's gate) and R8-R10.
            clean["child_parents"] = self._clean_parents(
                fc.get("child_parents"), clean["children"])
            known = fc.get("lover_child_known")
            known = None if known in (None, "") else str(known).strip().lower()
            if known not in (None, "public", "secret"):
                fail("family_custom.lover_child_known must be public, secret or unset.")
            clean["lover_child_known"] = known
            pl.family_custom = clean
        # THE APPEARANCE STEP (appearance M4): the dict is REBUILT here from
        # the catalogue, so only known fields with known values reach the
        # forge. A field not for his sex or age is dropped (the wizard hides
        # it; a stale one from before a gender switch is not an error). A
        # pick a coupling with another pick, or a CHOSEN physical trait,
        # forbids is refused — the server's own gate; the wizard greys them.
        pl.appearance = self._clean_appearance(pl.appearance, pl.gender, pl.age,
                                               pl.physical_traits)
        pl.tastes = self._clean_tastes(pl.tastes)
        # Preset/marital coherence: the preset wins where they conflict.
        if pl.family_preset == "widowed_with_heir":
            pl.marital_status = "widowed"
        # THE KIN-AGE LAW (R1-R7, db/kin_ages.py — the wizard's kinAges.ts is
        # its mirror): every chosen age must be one the forge can honour. Run
        # on the CLEANED dicts, after the marital coherence above.
        kin_errors = kin_ages.check({
            "age": pl.age, "gender": pl.gender,
            "marital_status": pl.marital_status,
            "family_preset": pl.family_preset,
            "family_custom": pl.family_custom, "household": pl.household,
            "spouse": pl.spouse,
        })
        if kin_errors:
            fail(" ".join(kin_errors))

    @staticmethod
    def _clean_appearance(raw, gender, age, physical_traits):
        """The Appearance picks, cleaned against physique.AXES."""
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("appearance must be an object.")
        picks = physique.normalise_picks(raw)
        clean = {}
        for k, v in picks.items():
            ax = physique.AXIS_BY_KEY.get(k)
            if ax is None:
                raise ValueError(f"Unknown appearance field '{k}'.")
            if k == "height_cm":
                if not isinstance(v, int):
                    raise ValueError("appearance.height_cm must be a whole number of cm.")
                lo, hi = physique.HEIGHT_PICKS[0], physique.HEIGHT_PICKS[-1]
                if not (lo <= v <= hi):
                    raise ValueError(f"appearance.height_cm must be between {lo} and {hi}.")
            elif v not in ax["values"]:
                raise ValueError(f"Unknown {ax['label'].lower()} '{v}'.")
            if gender not in ax["sexes"] or (
                    ax["min_age"] is not None and age < ax["min_age"]):
                continue            # not for this lord: dropped, not an error
            clean[k] = v
        refused = physique.check_picks(clean, gender, age, list(physical_traits or []))
        if refused:
            f, v, why = refused[0]
            raise ValueError(f"Appearance: {f} '{v}' cannot be chosen — {why}.")
        return clean

    @staticmethod
    def _clean_tastes(raw):
        """The lord's tastes, cleaned: enums checked, ages 16+ and in order
        (review decision 4). 'any' and blanks drop out (no preference); {} =
        blank. 'random' is KEPT, as 'random', on any key: the wizard's die
        (user, 2026-09-30) — fate picks a real value at the forge
        (physique.resolve_tastes, run_pipeline), and that value binds."""
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("tastes must be an object.")
        clean = {}
        for k, keys, noun in (("body_type", [b["key"] for b in physique.BODY_TYPES], "body type"),
                              ("hair", [h["key"] for h in physique.HAIR_TASTES], "hair taste")):
            v = str(raw.get(k) or "").strip().lower()
            if v in ("", "any"):
                continue
            if v == physique.TASTE_RANDOM:
                clean[k] = physique.TASTE_RANDOM
                continue
            if v not in keys:
                raise ValueError(f"Unknown {noun} '{raw.get(k)}'.")
            clean[k] = v
        for k in ("age_min", "age_max"):
            v = raw.get(k)
            if v in (None, "") or (isinstance(v, str) and v.strip().lower() == "any"):
                continue
            if isinstance(v, str) and v.strip().lower() == physique.TASTE_RANDOM:
                clean[k] = physique.TASTE_RANDOM
                continue
            ok, a = kin_ages.parse_age(v)
            if not ok or a is None:
                raise ValueError(f"tastes.{k} must be a whole number.")
            if a < physique.TASTE_AGE_MIN:
                raise ValueError(f"tastes.{k} must be at least {physique.TASTE_AGE_MIN}.")
            if a > 90:
                raise ValueError(f"tastes.{k} must be at most 90.")
            clean[k] = a
        if (isinstance(clean.get("age_min"), int) and isinstance(clean.get("age_max"), int)
                and clean["age_max"] < clean["age_min"]):
            raise ValueError("tastes.age_max must not be below tastes.age_min.")
        return clean

    @staticmethod
    def _clean_age(v, where):
        """One chosen age: None (Random) or a whole number."""
        ok, a = kin_ages.parse_age(v)
        if not ok:
            raise ValueError(f"{where} must be a whole number.")
        return a

    @staticmethod
    def _clean_ages(raw, count, where):
        """A list of chosen ages trimmed / padded (with None) to `count`."""
        if raw is None:
            raw = []
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"{where} must be a list.")
        out = [WorldGenParams._clean_age(v, where) for v in list(raw)[:count]]
        return out + [None] * (count - len(out))

    @staticmethod
    def _clean_parents(raw, count):
        """family_custom.child_parents trimmed / padded (with None) to the
        children count, each entry normalised by kin_ages.parse_parent."""
        if raw is None:
            raw = []
        if not isinstance(raw, (list, tuple)):
            raise ValueError("family_custom.child_parents must be a list.")
        out = []
        for i, v in enumerate(list(raw)[:count]):
            ok, w = kin_ages.parse_parent(v)
            if not ok:
                raise ValueError(
                    f"family_custom.child_parents: child {i + 1}'s parent must be "
                    f"spouse, wife:K, concubine:K, lover or unset.")
            out.append(w)
        return out + [None] * (count - len(out))

    @staticmethod
    def _validate_picks(picks, catalogue, limit, noun):
        known = set(catalogue["independent"])
        for group in catalogue["groups"]:
            known.update(group)
        if len(picks) > limit:
            raise ValueError(f"Pick at most {limit} {noun}s.")
        if len(set(picks)) != len(picks):
            raise ValueError(f"Duplicate {noun} picked.")
        for t in picks:
            if t not in known:
                raise ValueError(f"Unknown {noun} '{t}'.")
        for group in catalogue["groups"]:
            hits = [t for t in picks if t in group]
            if len(hits) > 1:
                raise ValueError(f"{noun.capitalize()}s {hits} are mutually exclusive.")

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def load(path):
        with open(path, "r", encoding="utf-8") as f:
            return WorldGenParams.from_json(json.load(f))

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)


def wealth_multiplier(wealth_id):
    for w in WEALTH_LEVELS:
        if w["id"] == wealth_id:
            return w["multiplier"]
    return 1.0


def scandal_rate(level_id):
    """The step-4b roll for a scandal level. Falls back to the 0.15 the forge
    used before the dial existed, so an unknown or absent id changes nothing."""
    for s in SCANDAL_LEVELS:
        if s["id"] == level_id:
            return s["rate"]
    return 0.15


def tier_styled_name(tier, gender, first_name, dynasty):
    """'Countess Maeve of Greyrock' — the gendered display name at genesis."""
    style = TIER_STYLE[tier][0 if gender == "Male" else 1]
    return f"{style} {first_name} {dynasty}".strip()
