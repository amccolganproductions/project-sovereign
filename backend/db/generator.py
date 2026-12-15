import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import json
import random
import os
import datetime
import zlib

from db import finance_model
from db.ages import INFANT_AGE, is_infant

# Load Traits Configuration

# The romance floor (db/ages.ROMANCE_MIN: 18 in every edition).
_ROMANCE_MIN = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN

def load_traits():
    traits_path = os.path.join(os.path.dirname(__file__), "traits.json")
    with open(traits_path, 'r') as f:
        return json.load(f)

# Extreme poles within a personality axis are rarer than the everyday ones —
# a county where every fourth intellect roll lands on Genius or Imbecile reads
# as farce. Weights are relative WITHIN the axis; unlisted poles default to 4.
POLE_WEIGHTS = {"Genius": 1, "Imbecile": 1}
DEFAULT_POLE_WEIGHT = 4


def pick_pole(group, rng=random):
    """Weighted pick of one pole from a mutually-exclusive trait axis."""
    return weighted_choice({t: POLE_WEIGHTS.get(t, DEFAULT_POLE_WEIGHT) for t in group}, rng=rng)


# Helper to pick an item from a weighted dictionary
def weighted_choice(choices, rng=random):
    total = sum(choices.values())
    r = rng.uniform(0, total)
    upto = 0
    for c, w in choices.items():
        if upto + w >= r:
            return c
        upto += w
    return list(choices.keys())[0]


# THE ONE-OFF TRAITS ARE NOT EQUALLY COMMON (user, 2026-11-04: "make lunatic
# weighted a bit lower ... it pops up quite often"; "make possessed also
# weighted low"). Weight 4 for the rest, 1 for these two.
INDEPENDENT_WEIGHTS = {"Lunatic": 1, "Possessed": 1}
DEFAULT_INDEPENDENT_WEIGHT = 4


def pick_independent(independent, rng=random):
    """One weighted pick of an independent trait, ONE 32-bit draw from `rng`
    (getrandbits(32), like the one rng.choice it replaces took - never a loop,
    so the stream moves the same whatever the weights)."""
    weights = [INDEPENDENT_WEIGHTS.get(t, DEFAULT_INDEPENDENT_WEIGHT) for t in independent]
    point = (rng.getrandbits(32) * sum(weights)) >> 32
    for t, w in zip(independent, weights):
        if point < w:
            return t
        point -= w
    return independent[-1]


def roll_personality(age, rng=random):
    """Roll (visible_traits, values, outlook) for a soul of `age`.

    Infants under INFANT_AGE have no personality yet: returns ([], [], None).
    At INFANT_AGE and older:
      - 3 visible traits (filtered for children under 13; independent traits adult-only)
      - values admired (rolled against the visible traits)
      - outlook (0..100 temperament)
    """
    if is_infant(age):
        return ([], [], None)

    traits_db = load_traits()
    groups = traits_db["visible_personality"]["mutually_exclusive_groups"]
    independent = traits_db["visible_personality"]["independent"]

    visible_traits = []
    if age < 13:
        # Age-appropriate visible personality traits for children under 13
        child_groups = []
        for group in groups:
            child_group = [t for t in group if t not in [
                "Lustful", "Chaste", "Drunkard", "Gluttonous", "Zealous", "Cynical",
                "Ambitious", "Content", "Just", "Arbitrary", "Paranoid",
                "Deceitful", "Loyal"
            ]]
            if child_group:
                child_groups.append(child_group)
        picked_groups = rng.sample(child_groups,
                                   min(YOUNG_TRAIT_AXES, len(child_groups)))
        for group in picked_groups:
            visible_traits.append(pick_pole(group, rng=rng))
        # Children under 13 do not get independent adult traits (Lunatic, Heretic, etc.)
    else:
        # 10% chance of an independent visible trait (Heretic, Lunatic...).
        # It TAKES AN AXIS'S PLACE (user, 10-20): the sheet is always
        # trait_axes_for(age) traits in all, never one more.
        indep = rng.random() < 0.10
        n_axes = trait_axes_for(age) - (1 if indep else 0)
        picked_groups = rng.sample(groups, min(n_axes, len(groups)))
        for group in picked_groups:
            visible_traits.append(pick_pole(group, rng=rng))
        if indep:
            visible_traits.append(pick_independent(independent, rng))

    # Values & outlook (soul epic) — rolled AFTER the visible traits,
    # because a value is defined AGAINST what this soul embodies. A trait is
    # the pole you ARE; a value is the pole you ADMIRE, and rolling the two
    # apart is what lets a Craven man honour Brave. See db/soul.py.
    #
    # Children get both: a boy admires his father's courage long before he has
    # any of his own, and outlook is temperament rather than experience.
    from db import soul as _soul
    values = _soul.roll_values(visible_traits, rng=rng)
    outlook = _soul.roll_outlook(rng=rng)
    return (visible_traits, values, outlook)

class MockCharacter:
    def __init__(self, name, age, gender, title_tier=None, is_noble=False, current_date=None):
        import uuid
        self.id = str(uuid.uuid4())
        self.name = name
        self.age = age
        self.gender = gender
        self.title_tier = title_tier
        self.is_noble = is_noble or (title_tier is not None)
        self.roles = []
        self.religion_id = None
        self.secret_religion_id = None
        
        # Calculate DOB. Anchor to the birthday `age` years before the current
        # date, then step back a random 0-300 days so the last birthday has
        # already passed — otherwise a random month/day after the start date
        # leaves everyone a year YOUNGER than requested on the Jan 1 start.
        ref = current_date or datetime.date(1066, 1, 1)
        try:
            anniversary = ref.replace(year=ref.year - age)
        except ValueError:  # 29 Feb in a non-leap year
            anniversary = ref.replace(year=ref.year - age, day=28)
        self.dob = anniversary - datetime.timedelta(days=random.randint(0, 300))
            
        # Generation
        self.visible_traits = []
        self.physical_traits = []
        self.physique = ""
        self.hidden_traits = []
        # The soul sheet (db/soul.py). `values` and `outlook` are DICE; `soul`
        # is the LLM-written sheet, filled lazily on first parley.
        self.values = []
        self.outlook = 50
        self.soul = ""
        self.sexuality = ""
        self.health = 0
        self.piety = 0
        self.stress = 0
        self.gold = 0
        self.military_strength = 0
        self.realm_gold = 0
        self.realm_military_strength = 0
        
    def __repr__(self):
        return f"[{self.name} | Age: {self.age} | DOB: {self.dob} | Sex: {self.gender} | Traits: {self.visible_traits}]"

# How many visible personality traits a soul holds (user, 10-20): an adult
# four, a child or youth three. A youth who comes of age gains the fourth on
# the day (lifecycle_engine._coming_of_age_traits -> add_coming_of_age_trait).
# The 10% independent trait (Lunatic, Heretic...) COUNTS toward the number: it
# takes an axis's place, never a fifth.
ADULT_TRAIT_AXES = 4
YOUNG_TRAIT_AXES = 3


def trait_axes_for(age):
    from db.ages import ADULT_AGE
    return ADULT_TRAIT_AXES if (age or 0) >= ADULT_AGE else YOUNG_TRAIT_AXES


def add_coming_of_age_trait(visible, salt):
    """The fourth trait a youth gains at ADULT_AGE: one pole from an axis they
    hold nothing on yet, seeded by `salt` (never the global random stream).
    An independent trait already held counts toward the four. Returns the new
    trait list, or None when they already hold enough."""
    import zlib as _zlib
    groups = load_traits()["visible_personality"]["mutually_exclusive_groups"]
    vis = [t for t in (visible or []) if str(t).strip()]
    if len(vis) >= ADULT_TRAIT_AXES:
        return None
    held = [g for g in groups if any(t in g for t in vis)]
    free = [g for g in groups if g not in held]
    if not free:
        return None
    rng = random.Random(_zlib.crc32(f"come-of-age:{salt}".encode()))
    return vis + [pick_pole(rng.choice(free), rng=rng)]


_SEXUALITY_WEIGHTS = {"Heterosexual": 88, "Bisexual": 7, "Homosexual": 4, "Asexual": 1}


def roll_adult_coming_of_age(existing_visible, existing_hidden, rng, *,
                             age, gender="", current_sexuality=""):
    """Deterministic coming-of-age transitions using `rng` only (OI-3236).
    At >= CHILD_AGE (13): replaces empty/'Asexual / Undeveloped' sexuality.
    At >= ADULT_AGE (16) when len(existing_visible) < ADULT_TRAIT_AXES (idempotent
    gate): tops visible traits to 4 (all axes + 10% independent), rolls hidden
    conditions/scandals (excluding spontaneous Vampire) + Against Nature (>=18),
    and returns Zealous/Cynical piety_delta."""
    from db.ages import ADULT_AGE, CHILD_AGE

    age_i = int(age or 0)
    vis0 = [t for t in (existing_visible or []) if str(t).strip()]
    hid0 = [t for t in (existing_hidden or []) if str(t).strip()]
    vis, hid = list(vis0), list(hid0)
    sex = str(current_sexuality or "").strip()
    piety_delta = 0.0

    if age_i >= CHILD_AGE and (not sex or "undeveloped" in sex.lower()):
        sex = weighted_choice(_SEXUALITY_WEIGHTS, rng=rng)

    if age_i >= ADULT_AGE and len(vis0) < ADULT_TRAIT_AXES:
        traits_db = load_traits()
        groups = traits_db["visible_personality"]["mutually_exclusive_groups"]
        independent = traits_db["visible_personality"]["independent"]
        if not any(t in independent for t in vis) and independent and rng.random() < 0.10:
            vis.append(pick_independent(independent, rng=rng))
        need = ADULT_TRAIT_AXES - len(vis)
        if need > 0:
            free = [g for g in groups if not any(t in g for t in vis)]
            for grp in rng.sample(free, min(need, len(free))):
                vis.append(pick_pole(grp, rng=rng))
        added = set(vis) - set(vis0)
        piety_delta = (30.0 if "Zealous" in added else 0.0) - (30.0 if "Cynical" in added else 0.0)

        cond_w = traits_db.get("hidden_personality_conditions") or {}
        if cond_w and not any(t in cond_w for t in hid) and rng.random() < _CONDITION_RATE:
            cond = weighted_choice(cond_w, rng=rng)
            if cond and cond not in hid:
                hid.append(cond)
                if cond == "Schizoid" and rng.random() < 0.80:
                    sex = "Asexual"

        stub = type("_S", (), {"age": age_i, "sexuality": sex, "gender": gender})()
        if (age_i >= AGAINST_NATURE_MIN_AGE and AGAINST_NATURE not in hid
                and _scandal_fits(AGAINST_NATURE, stub) and rng.random() < AGAINST_NATURE_RATE):
            hid.append(AGAINST_NATURE)
        scand_w = traits_db.get("hidden_scandalous_traits") or {}
        if scand_w and not any(t in scand_w and t != AGAINST_NATURE for t in hid) and rng.random() < _SCANDAL_RATE:
            drawn = _draw_scandalous(scand_w, stub, rng=rng, exclude=("Vampire",))
            if drawn and drawn not in hid:
                hid.append(drawn)

    return {"visible_traits": vis, "hidden_traits": hid,
            "sexuality": sex, "piety_delta": float(piety_delta)}


def trait_floor(visible, hidden, name, age, gender, current_date, salt):
    """NO HALF-BAKED SOULS: sanitize junk entries ('' from thin census
    mints) and top up a sparse temperament from a fresh deterministic
    roll — never removing what canon already stamped. Returns
    (visible, hidden, topped_up)."""
    import zlib as _zlib
    vis = [t for t in (visible or []) if str(t).strip()]
    hid = [t for t in (hidden or []) if str(t).strip()]
    if len(vis) >= 2:
        return vis, hid, False
    state = random.getstate()
    random.seed(_zlib.crc32(f"trait-floor:{salt}".encode()))
    try:
        fresh = generate_character(name, age, gender,
                                   current_date=current_date)
    finally:
        random.setstate(state)
    # A pole is never added beside its own axis's other pole (a Zealous soul gains no Cynical, a Drunkard no Temperate,
    # a Diligent no Lazy): the axes are traits.json's mutually exclusive groups; an independent trait has none.
    groups = load_traits()["visible_personality"]["mutually_exclusive_groups"]
    for t in fresh.visible_traits or []:
        if len(vis) >= trait_axes_for(age):
            break
        if t and str(t).strip() and t not in vis:
            if any(t in g and any(v in g for v in vis) for g in groups):
                continue
            vis.append(t)
    for t in fresh.hidden_traits or []:
        if len(hid) >= 2:
            break
        if t and str(t).strip() and t not in hid:
            hid.append(t)
    return vis, hid, True


def top_up_thin_traits(conn, cid):
    """Heal an ALREADY-ENRICHED soul whose trait sheet came out half-baked
    (a thin census pre-roll kept canon by an older enrichment, junk ''
    entries and all). Prose is untouched; visible/hidden traits fill to
    the floor and the values re-roll against what the soul now embodies.
    True if healed."""
    import datetime as _dt
    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, c.dob, "
        "c.visible_traits, c.hidden_traits, "
        "coalesce(c.is_placeholder, false)", {"id": cid})
    if not res.has_next():
        return False
    name, gender, dob, vis0, hid0, thin = res.get_next()
    if thin:
        return False  # a placeholder enriches whole through the normal door
    d_res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    game_date = (d_res.get_next()[0] if d_res.has_next()
                 else _dt.date(1066, 1, 1))
    age = 30
    if game_date and dob:
        age = game_date.year - dob.year - (
            (game_date.month, game_date.day) < (dob.month, dob.day))
    vis, hid, topped = trait_floor(vis0, hid0, name, age, gender,
                                   game_date, cid)
    if not topped:
        return False
    from db import soul as _soul_fix
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
        "c.hidden_traits = $h, c.values = $vals",
        {"id": cid, "v": vis, "h": hid,
         "vals": _soul_fix.roll_values(vis)})
    print(f"[traits] floor healed {name} ({', '.join(vis)})")
    # A top-up that dealt Vampire deals the whole of it (vampires epic V1):
    # this soul is a DB row, so through the one turning door.
    try:
        from db import vampire as _vampire
        if _vampire.is_vampire(hid) and not _vampire.is_vampire(hid0):
            _vampire.make_vampire(
                conn, cid, (game_date.toordinal() * 1440) if game_date else 0,
                fresh=False, turned_age=vampire_turned_age(cid, age))
    except Exception as exc:
        print(f"[traits] vampire top-up skipped for {cid}: {exc}")
    return True


# A scandal the soul could not possibly commit is not a secret, it is a bug.
# Measured on earth-9 before this gate existed: all THREE souls dealt the
# same-sex trait were recorded Heterosexual, and one of them was a woman
# carrying a trait the period only ever levelled at men.
#
# Only what is KNOWN at roll time can be gated here — kin and spouses are not
# built yet. "Has an eligible sibling" (Incestuous) and "has a spouse"
# (Adulterer) are settled later, by the partner pass in population_engine,
# which drops a trait it cannot find a second party for.
_SEXUAL_SCANDALS = {"Adulterer", "Incestuous", "Against Nature"}


def _scandal_fits(trait, char):
    """Can THIS soul plausibly hold this scandal, on what we know so far?"""
    sexuality = (char.sexuality or "").lower()
    if trait in _SEXUAL_SCANDALS and sexuality.startswith("asexual"):
        return False
    if trait == "Against Nature":
        # The sin against nature needs a soul who would seek it.
        return sexuality in ("homosexual", "bisexual")
    return True


# AGAINST NATURE HAS ITS OWN ROLL (user, drama arcs round 6, 2026-10-20).
# Gated on sexuality and drawn inside the general 15% scandal draw, it landed
# on about one soul in four hundred even with a x6 boost — a court of sixty
# held none, and a player who chose Homosexual met nobody like him who carried
# the scandal. Now 35% of the Homosexual and Bisexual souls of sixteen or over
# hold it, on the soul's OWN stream (`against_nature:<id>`), never the global
# one: generate_character draws exactly as many global numbers as before.
# The trait is struck from _draw_scandalous's pool so it is never dealt
# twice; that draw is still ONE weighted_choice over the (smaller) pool, so
# the draw count holds there too. A soul may now carry Against Nature AND one
# other scandal.
AGAINST_NATURE = "Against Nature"
AGAINST_NATURE_RATE = 0.35
AGAINST_NATURE_MIN_AGE = _ROMANCE_MIN


def roll_against_nature(char):
    """True when this soul is dealt Against Nature: 16 or over, Homosexual or
    Bisexual (_scandal_fits — never an asexual soul), and the soul's own
    seeded draw under AGAINST_NATURE_RATE. Pure; touches no global state."""
    if (getattr(char, "age", 0) or 0) < AGAINST_NATURE_MIN_AGE:
        return False
    if not _scandal_fits(AGAINST_NATURE, char):
        return False
    return random.Random(f"against_nature:{char.id}").random() < AGAINST_NATURE_RATE

# THE WIZARD'S SCANDAL DIAL, held as module state on purpose.
# `generate_character` has twenty-two call sites across population_engine,
# household_generator, this module and two probes, and generator.py has never
# seen a `params` object at all. Threading a keyword through all of them to
# carry one float would touch every caller for nothing. So the forge sets
# these once at its top (population_engine.run_pipeline) exactly as
# load_traits() already works as module state, and every roll below reads
# them.
#
# THE DEFAULTS ARE THE OLD CONSTANTS. Both were a flat 0.15 written inline,
# so anything that calls generate_character without setting them — every
# probe, every in-play mint — behaves precisely as it did before the dial.
_SCANDAL_RATE = 0.15      # step 4b: a hidden scandalous trait
_CONDITION_RATE = 0.15    # step 4: a hidden personality condition


def set_scandal_rates(scandal=None, condition=None):
    """Set the forge-wide odds for the two hidden-trait rolls. Pass None to
    leave one where it is. The wizard moves `scandal` only — a condition is
    neurodivergence, not a scandal, and no realm should hold more autistic
    souls for being lurid."""
    global _SCANDAL_RATE, _CONDITION_RATE
    if scandal is not None:
        _SCANDAL_RATE = float(scandal)
    if condition is not None:
        _CONDITION_RATE = float(condition)


def _draw_scandalous(weights, char, rng=random, exclude=()):
    """Draw one scandalous trait this soul could actually be guilty of.

    FILTERS rather than re-draws: dropping the impossible entries and
    renormalising keeps the relative odds of everything that remains, and
    keeps the overall 15% scandal rate exactly where it was. A re-draw loop
    would quietly depress both.
    """
    # A SEXUAL scandal needs a soul of the romance floor (18); the non-sexual
    # ones keep the general 16+ roll (generate_character 4b).
    _grown = (getattr(char, "age", 0) or 0) >= _ROMANCE_MIN
    excl = set(exclude or ())
    pool = {t: w for t, w in weights.items()
            if t != AGAINST_NATURE and t not in excl and _scandal_fits(t, char)
            and (_grown or t not in _SEXUAL_SCANDALS)}
    if not pool:
        return None
    return weighted_choice(pool, rng=rng)


# ---------------------------------------------------------------------------
# A VAMPIRE AT THE FORGE (vampires epic V1, R14)
# ---------------------------------------------------------------------------
# A soul dealt the hidden trait Vampire is a vampire IN FULL, not a token: the
# physical trait Strong (its rivals in traits.json's mutually exclusive groups
# struck — today Frail), and a body that stopped ageing the day it turned.
# `turned_age` comes from the soul's OWN stream, vampire:turned:{cid} — never
# the body stream (roll_physique's physique:{cid}, frozen by physique_probe)
# and never the global `random` the rest of the forge draws from, so no draw
# in any existing stream is added or moved. The sheet is rolled again AT THE
# TURNED AGE with Strong in place (roll_physique keeps its own per-soul rng,
# so the re-roll is the same body a mortal of that age and those traits would
# have had) and `turned_age` is written into it, the way `twin_anchor` rides.
# In-memory forge objects only; a soul turned in play (a bite) goes through
# vampire.make_vampire, the one turning door for DB rows. Thirst needs no seed
# here: an unwritten need_thirst reads full (needs.thirst_level's default).

def vampire_turned_age(cid, age):
    """The age a forge vampire's body stopped at: min(age, 18 + 0..17), on
    the soul's own stream (R14)."""
    rng = random.Random(f"vampire:turned:{cid}")
    try:
        age = int(age)
    except (TypeError, ValueError):
        age = 30
    return min(age, 18 + rng.randint(0, 17))


def strong_body(physical_traits):
    """The physical traits with Strong in and its exclusive rivals out."""
    rivals = set()
    for grp in load_traits()["physical"]["mutually_exclusive_groups"]:
        if "Strong" in grp:
            rivals.update(t for t in grp if t != "Strong")
    out = [t for t in (physical_traits or []) if t not in rivals]
    if "Strong" not in out:
        out.append("Strong")
    return out


def forge_vampire(char, age, gender=None):
    """Make an in-memory forge soul a vampire in full, when its hidden traits
    hold Vampire: Strong, and the body sheet re-rolled at `turned_age` with
    the key stamped in. Returns the turned age, or None for a mortal (who is
    left exactly as it was)."""
    from db.vampire import is_vampire, TURNED_AGE_KEY
    if not is_vampire(getattr(char, "hidden_traits", None)):
        return None
    from db.physique import roll_physique
    char.physical_traits = strong_body(char.physical_traits)
    turned = vampire_turned_age(char.id, age)
    sheet = roll_physique(char.id, gender or char.gender, turned,
                          char.physical_traits,
                          visible_traits=char.visible_traits)
    sheet[TURNED_AGE_KEY] = int(turned)
    char.physique = json.dumps(sheet)
    return turned


def generate_character(name, age, gender, title_tier=None, is_noble=False, current_date=None):
    char = MockCharacter(name, age, gender, title_tier, is_noble, current_date)
    traits_db = load_traits()
    
    # 1. Sexuality (Guaranteed 1)
    if age < 13:
        char.sexuality = "Asexual / Undeveloped"
    else:
        sexuality_weights = {"Heterosexual": 88, "Bisexual": 7, "Homosexual": 4, "Asexual": 1}
        char.sexuality = weighted_choice(sexuality_weights)
    
    # 2. Personality: Visible Traits, Values & Outlook
    vis, vals, outl = roll_personality(age)
    char.visible_traits = vis
    char.values = vals
    if outl is not None:
        char.outlook = outl

    # 3. Physical Traits (0 to 2)
    # Weights: 67% None, 15% Positive, 13% Negative, 5% Rare
    # We map categories to actual traits to pick from.
    phys_groups = traits_db["physical"]["mutually_exclusive_groups"]
    phys_indep = traits_db["physical"]["independent"]

    positive = ["Beautiful/Handsome", "Comely", "Strong"]
    negative = ["Homely", "Hideous", "Frail"]
    # Every independent trait, straight from traits.json — not a hand-copied
    # three. Blind, Clubfooted, Hunchbacked, Lisping and Stuttering are
    # all offered by the wizard but used to be undrawable as a FIRST trait:
    # their only route in was the 5% second-trait draw below, which itself only
    # fires when a first trait landed, so each sat at roughly 0.17% of souls and
    # effectively never appeared in a world. Sourcing the pool from the catalog
    # also means a trait added to traits.json enters fate automatically.
    rare = list(phys_indep)

    # Spread over eight traits instead of three, the old 2% would have made each
    # one nearly THREE TIMES rarer than Albino/Dwarf/Giant were before. 5% holds
    # the per-trait rate about where it was (~0.625% each) while making the other
    # five reachable: roughly one soul in twenty now carries a distinctive mark.
    roll1_weights = {"none": 67, "positive": 15, "negative": 13, "rare": 5}
    roll1_cat = weighted_choice(roll1_weights)
    
    picked_physical = set()
    
    def pick_physical(category):
        if category == "positive": return random.choice(positive)
        if category == "negative": return random.choice(negative)
        if category == "rare": return random.choice(rare)
        return None
        
    first_trait = pick_physical(roll1_cat)
    if first_trait:
        picked_physical.add(first_trait)
        
        # 5% chance for a second trait if first one applied
        if random.random() < 0.05:
            # Pick from remaining independent to avoid mutually exclusive conflicts easily
            available_second = [t for t in phys_indep if t not in picked_physical]
            if available_second:
                picked_physical.add(random.choice(available_second))
                
    char.physical_traits = list(picked_physical)

    # 3b. Physique sheet — rolled AFTER physical traits so Strong/Frail/
    # Giant/Dwarf/Albino bias the body coherently (see db/physique.py).
    # No faith and no roles yet (the caller assigns both), so no religion_id:
    # the sheet goes out without facial_hair, and the beard is stamped where
    # the faith is assigned (population_engine's realm pass, the mint sites).
    from db.physique import roll_physique
    char.physique = json.dumps(roll_physique(char.id, gender, age, char.physical_traits, visible_traits=char.visible_traits))

    # 4. Hidden Personality Conditions (0 to 1)
    # 15% overall roll chance for exactly one (Must be 16 or older)
    #
    # ROLLED BEFORE THE SCANDAL, and that order is load-bearing: Schizoid
    # rewrites the soul's sexuality below, and the scandal draw now READS
    # sexuality to decide what it may deal. Drawn the old way round, a soul
    # could take Against Nature and then be turned Asexual underneath it.
    if age >= 16 and random.random() < _CONDITION_RATE:
        cond_weights = traits_db.get("hidden_personality_conditions", {})
        if cond_weights:
            selected_condition = weighted_choice(cond_weights)
            char.hidden_traits.append(selected_condition)

            # Schizoid / Asexual merge: 80% chance of Asexual sexuality
            if selected_condition == "Schizoid" and random.random() < 0.80:
                char.sexuality = "Asexual"

    # 4a. AGAINST NATURE, its own roll on its own stream (roll_against_nature):
    # after the condition roll, which may have turned the soul Asexual.
    if roll_against_nature(char):
        char.hidden_traits.append(AGAINST_NATURE)

    # 4b. Hidden Traits (0 to 1; never Against Nature, rolled just above)
    # 15% roll by default, and whatever the wizard's scandal dial says
    # otherwise (Must be 16 or older). See set_scandal_rates.
    if age >= 16 and random.random() < _SCANDAL_RATE:
        scand_weights = traits_db.get("hidden_scandalous_traits", {})
        if scand_weights:
            drawn = _draw_scandalous(scand_weights, char)
            if drawn:
                char.hidden_traits.append(drawn)

    # 4c. A VAMPIRE IN FULL (see forge_vampire): Strong and the ageless body,
    # BEFORE the health roll below so its Strong bonus is the vampire's too.
    # Draws nothing from this stream.
    forge_vampire(char, age, gender)

    # 5. Core Stats
    # Piety
    char.piety = random.randint(0, 100)
    if "Zealous" in char.visible_traits: char.piety = min(100, char.piety + 30)
    if "Cynical" in char.visible_traits: char.piety = max(0, char.piety - 30)
    
    # Stress: a household at rest, with a couple of souls in every keep who
    # are not (the user, 2026-09-10: "cap it at 0-40, with two outliers").
    # At 0-80 nearly half a fresh household read "stretched thin" and the
    # first afternoon was all strain-talk and unwinding. ~3% of ~60 heads
    # is the two outliers.
    if random.random() < 0.03:
        char.stress = random.randint(55, 80)
    else:
        # The SAME draw as before (randint(0, 40)), mapped onto the soul's resting point
        # (-5..+10 around it): a different range consumes the shared random stream
        # differently and every later forge draw shifts (kin_ages / lover_child goldens).
        _roll = random.randint(0, 40)
        from db import affect as _affect_gen
        _rp = _affect_gen.resting_point(
            list(char.visible_traits) + list(char.hidden_traits), char.outlook)
        char.stress = max(0, min(100, _rp - 5 + (_roll * 15) // 40))
    
    # Health
    base_health = random.randint(60, 100) - (age // 2)
    if "Strong" in char.physical_traits: base_health += 15
    if "Frail" in char.physical_traits: base_health -= 15
    char.health = max(0, min(100, base_health))
    
    # 6. Wealth & Military (Realm vs Personal). All coin is SILVER PENCE
    # (finance_model doctrine; £1 = 240d) — realm coffers band by tier.
    if title_tier == "Emperor":
        char.realm_gold = finance_model.stream_roll(random, "Emperor", finance_model.SEED_REALM["Emperor"])
        char.realm_military_strength = random.randint(4000, 7500)
    elif title_tier == "King":
        char.realm_gold = finance_model.stream_roll(random, "King", finance_model.SEED_REALM["King"])
        char.realm_military_strength = random.randint(2000, 4000)
    elif title_tier == "Duke":
        char.realm_gold = finance_model.stream_roll(random, "Duke", finance_model.SEED_REALM["Duke"])
        char.realm_military_strength = random.randint(750, 2000)
    elif title_tier == "Count":
        char.realm_gold = finance_model.stream_roll(random, "Count", finance_model.SEED_REALM["Count"])
        char.realm_military_strength = random.randint(250, 750)
    elif is_noble:
        char.realm_gold = 0
        char.realm_military_strength = 0
        char.gold = random.randint(*finance_model.SEED_LANDLESS_NOBLE)
        char.military_strength = 0
    else:
        char.realm_gold = 0
        char.realm_military_strength = 0
        char.gold = random.randint(*finance_model.SEED_PEASANT)
        char.military_strength = 0

    # Rulers carry a privy purse: a small share of the realm coffers
    if title_tier:
        char.gold = int(char.realm_gold * finance_model.PURSE_FRAC)
        char.military_strength = int(char.realm_military_strength * 0.05)
        
    return char


# Evaluates Trait Synergy — AFFINITY: "we are alike; you are easy company."
# ±12, down from ±20 (soul epic M3): homophily is real but it was the ONLY
# character-driven channel, doing esteem's job badly. Now that admiring a
# pole is its own channel (calculate_esteem), likeness pays less.
_SYNERGY_GROUPS = None


def _synergy_groups():
    """The visible-personality axes, read from traits.json ONCE per process.
    evaluate_trait_synergy runs twice per first glance, and a freshly staffed
    keep casts some fourteen thousand of them: re-opening and re-parsing the
    file every time was over a second of a first visit. Only ever read here,
    never mutated, so a shared copy is safe."""
    global _SYNERGY_GROUPS
    if _SYNERGY_GROUPS is None:
        _SYNERGY_GROUPS = load_traits()["visible_personality"]["mutually_exclusive_groups"]
    return _SYNERGY_GROUPS


def evaluate_trait_synergy(char_a, char_b):
    groups = _synergy_groups()

    synergy = 0
    # Same traits (+12)
    for trait in char_a.visible_traits:
        if trait in char_b.visible_traits:
            synergy += 12

    # Opposing traits (-12)
    for trait_a in char_a.visible_traits:
        for group in groups:
            if trait_a in group:
                for trait_b in char_b.visible_traits:
                    if trait_b in group and trait_b != trait_a:
                        synergy -= 12
    return synergy


# --- Esteem (soul epic M3) ---------------------------------------------------
# The second character-driven regard channel. Affinity asks "are we alike?";
# esteem asks "are you what I HONOUR?" — my values against YOUR traits,
# independent of what I am. An honest man warms to an honest man and cools on
# a liar. The charged case is the SHORTFALL: you embody a pole I admire and
# fall short of. That is either admiration (you are the proof it can be done)
# or envy (you are a living reproach) — decided ONCE per pair, by who I am,
# and stored on the ESTEEM_OF edge (`reproach`), because a feeling this
# personal must not re-roll itself every time two people share a room.

# Traits that turn a shortfall toward admiration / toward envy.
_ESTEEM_GRACIOUS = ("Humble", "Content", "Compassionate", "Forgiving",
                    "Trusting", "Loyal")
_ESTEEM_BITTER = ("Arrogant", "Ambitious", "Vengeful", "Paranoid",
                  "Wrathful", "Greedy")

ESTEEM_EMBODY = 15     # you are a pole I admire
ESTEEM_TRAMPLE = -15   # you are the OPPOSITE of a pole I admire
ESTEEM_ADMIRE = 25     # (== virtues.ADMIRE_ESTEEM, kept for readers of this name)
# The shortfall, curdled (envy), is HIGH esteem + LOW opinion (esteem-flags epic,
# 2026-10-20): virtues.ENVY_ESTEEM / ENVY_OPINION. Admiration's tug on
# attraction is virtues.admire_pull (one rule, seed roll and play alike).


def rolled_poles(values, my_traits, target_traits):
    """The shortfall poles esteem_core rolls grace-or-gall on for this pair:
    v in the target's traits AND OPPOSITE[v] in mine. Seed paths store them
    comma-joined in ESTEEM_OF.rolled so play never re-rolls the same pole (U4)."""
    from db import soul as _soul
    mine = set(my_traits or [])
    theirs = set(target_traits or [])
    return [v for v in (values or [])
            if v in theirs and _soul.OPPOSITE.get(v) in mine]


def esteem_core(values, my_traits, outlook, target_traits, pair_key="",
                jealousy=50):
    """(score, reproach, admired, opinion_delta) from primitives — dict- and
    Mock-friendly. opinion_delta is the FLAG's opinion term (admire
    +ADMIRE_OPINION, envy ENVY_OPINION, summed like the score); plain esteem
    no longer feeds opinion. Envy adds +ENVY_ESTEEM: HIGH esteem, LOW opinion.

    pair_key seeds the shortfall roll so a given evaluator's verdict on a
    given soul never changes between meetings.

    jealousy: the evaluator's hidden disposition (db/jealousy.py), a dial on
    how readily the shortfall turns to envy: zero at 50, -((D-50)//3) off
    the lean. It never changes WHAT is judged, only the grace-or-gall roll.
    """
    from db import soul as _soul
    from db import virtues as _virtues
    vals = list(values or [])
    if not vals:
        return 0, False, False, 0
    mine = set(my_traits or [])
    theirs = set(target_traits or [])
    o = 50 if outlook is None else int(outlook)
    rng = random.Random(zlib.crc32(f"esteem:{pair_key}".encode()))

    score, reproach, admired, op_delta = 0, False, False, 0
    for v in vals:
        opp = _soul.OPPOSITE.get(v)
        if v in theirs:
            if opp and opp in mine and not (admired or reproach):
                # They are what I mean to be and am not. Grace or gall -
                # ONCE per pair: a second shortfall pole is plain embodiment,
                # never a second flag (a soul cannot both envy and admire
                # the same person; Argon, 10-20).
                lean = sum(8 for t in _ESTEEM_GRACIOUS if t in mine)
                lean -= sum(8 for t in _ESTEEM_BITTER if t in mine)
                lean += (o - 50) // 3   # sunny admires; bleak cannot forgive
                lean -= (int(jealousy) - 50) // 3   # jealous: readier to envy
                if rng.randint(1, 100) + lean > 45:
                    score += _virtues.ADMIRE_ESTEEM
                    op_delta += _virtues.ADMIRE_OPINION
                    admired = True
                else:
                    score += _virtues.ENVY_ESTEEM
                    op_delta += _virtues.ENVY_OPINION
                    reproach = True
            else:
                score += ESTEEM_EMBODY
        if opp and opp in theirs:
            score += ESTEEM_TRAMPLE
    return max(-100, min(100, score)), reproach, admired, op_delta


def _mock_jealousy(evaluator):
    """A forged soul's disposition: its own attribute when it has one, else the
    SAME pure deal the front door (db/jealousy.jealousy_of) will later store."""
    j = getattr(evaluator, "jealousy", None)
    if isinstance(j, int) and j >= 0:
        return j
    try:
        from db import jealousy as _jl
        return _jl.deal(getattr(evaluator, "id", ""),
                        getattr(evaluator, "visible_traits", []) or [])
    except Exception:
        return 50


def calculate_esteem(evaluator, target):
    """MockCharacter form of esteem_core (world-gen and probes):
    (score, reproach, admired, opinion_delta)."""
    return esteem_core(
        getattr(evaluator, "values", []) or [],
        getattr(evaluator, "visible_traits", []) or [],
        getattr(evaluator, "outlook", 50),
        getattr(target, "visible_traits", []) or [],
        pair_key=f"{getattr(evaluator, 'id', '')}:{getattr(target, 'id', '')}",
        jealousy=_mock_jealousy(evaluator))

def calculate_opinion(char_a, char_b, is_family=False, esteem=0):
    # 1. Base Roll (Full range to allow extremely high/low start relationships)
    score = random.randint(-100, 100)

    # 2 & 3. Trait Synergy (affinity: likeness, ±12)
    score += evaluate_trait_synergy(char_a, char_b)

    # 3b. The esteem FLAG's opinion term (keyword kept as `esteem=`; callers
    # pass calculate_esteem's 4th item, opinion_delta: admire +ADMIRE_OPINION,
    # envy ENVY_OPINION, else 0). Plain esteem no longer feeds opinion, so
    # liking and respect are separate except through the flags. The caller
    # computes it once so the ESTEEM_OF edge and the opinion carry the SAME verdict.
    score += int(esteem or 0)

    # 4. Family
    if is_family:
        score += 30

    return max(-100, min(100, score))


def calculate_attraction(evaluator, target, is_closely_related=False,
                         is_spouse=False, admiration=False):
    # The running total is allowed to swing PAST +/-100 while the modifiers land;
    # it is clamped once, on the way out. That deferral is deliberate and load-
    # bearing — clamp an intermediate and you silently eat whichever modifier
    # arrives at a rail. A perfect roll on a beautiful sibling must read
    # 100 + 30 - 80 = 50, not (clamp 100) - 80 = 20: the beauty was rolled, so it
    # counts, and the taboo takes its 80 from the honest sum. Every modifier here
    # is therefore a plain += into one accumulator, and their ORDER is cosmetic.
    # (bond_gate_probe section 6 pins this. Do not "tidy" it.)
    #
    # 1. Base Roll — NARROWED from +/-100 on 2026-09-06, and the narrowing is
    # the point of the taste pass below, not a tuning tweak. At +/-100 the dice
    # outvoted every other term in this function, so a soul's lovers had no
    # look in common: the five women a man scored highest shared 27.7% of their
    # features against 26.1% for five drawn at random. A type (sd 34, db/
    # taste.py) can only assert itself against a roll of this width. Measured
    # both ways on a 140x140 court, agreement on the three features a man
    # actually cares about went from +0.4 points over chance to +9.7. Widen
    # this roll again and the types go back to being decoration.
    score = random.randint(-70, 70)

    # Spouse Attraction Bonus
    if is_spouse:
        score += 40
        
    # 2. Incest Penalty
    if is_closely_related:
        score -= 80
        
    # 3. Sexuality Mismatch
    mismatch = False
    if evaluator.sexuality == "Heterosexual" and evaluator.gender == target.gender: mismatch = True
    if evaluator.sexuality == "Homosexual" and evaluator.gender != target.gender: mismatch = True
    if evaluator.sexuality == "Asexual": mismatch = True
    if mismatch:
        score -= 80
        
    # 4. Physical Traits (Target)
    if "Beautiful/Handsome" in target.physical_traits: score += 30
    elif "Hideous" in target.physical_traits: score -= 30
    elif "Comely" in target.physical_traits: score += 15
    elif "Homely" in target.physical_traits: score -= 15
    
    # 4b. HIS TYPE, AND HIS ANTI-TYPE (db/taste.py). The beauty tier above is
    # a verdict the whole world agrees on; this is the private one. Three
    # ranked feature axes drawn from the evaluator's id — her hair, her build,
    # the age she reads — +/-141 at the rails — so who a soul loves comes
    # out consistent instead of dice-salad. Reads the TARGET's physique sheet
    # and rolls NOTHING: a stray draw from the global stream here would shift
    # every later roll in the world-gen loop and change every seeded world.
    # Scores a flat 0 when either soul has no sheet (MockCharacter, a
    # placeholder), which is what keeps bond_gate_probe's arithmetic honest.
    from db.taste import taste_score
    score += taste_score(evaluator, target)

    # 5. Trait Synergy
    synergy = evaluate_trait_synergy(evaluator, target)
    # Attraction weighs likeness at 3/4 of opinion's rate
    score += int(synergy * 0.75)

    # 5b. Admiration pulls (soul M3): they embody a pole this soul honours
    # and falls short of, taken graciously — hero-worship has a tug. A plain
    # += into the accumulator like every other modifier; the minor-mask and
    # sexuality gates below still have the last word.
    if admiration:
        from db import virtues
        from db import ages as _ages_adm
        adults = (evaluator.age >= _ages_adm.ROMANCE_MIN
                  and target.age >= _ages_adm.ROMANCE_MIN)
        score += virtues.admire_pull(
            adults, is_closely_related,
            virtues.orientation_ok(evaluator.sexuality, evaluator.gender,
                                   target.gender))
    
    # 6. Age Penalty
    age_gap = abs(evaluator.age - target.age)
    if age_gap > 15:
        score -= (age_gap - 15) * 2
        
    # The "Minor Override" Mask:
    # Romance does not exist around the under-16, in either direction — if
    # either soul is a minor the effective score pins to -100. World-gen
    # stores THIS masked value (the raw first element remains for
    # diagnostics), so no crush, lover edge, or dossier bar can ever arise
    # involving a child.
    masked_score = score
    if evaluator.age < _ROMANCE_MIN or target.age < _ROMANCE_MIN:
        masked_score = -100

    return max(-100, min(100, score)), max(-100, min(100, masked_score))


def calculate_trust(evaluator, target, is_family=False):
    # 0. Base Roll — the history we never simulated. These people had lives
    # before turn 0: favours done, confidences kept, a bad first impression at
    # a wedding twenty years ago. Without a roll, trust is a pure function of
    # traits, so any two trait-less souls trust each other by EXACTLY 0 and the
    # world's trust bars all pile onto the same tick. The range is deliberately
    # wide (opinion/attraction roll the full +/-100) but not that wide: trust is
    # still mostly EARNED from what a person is, and a strong trait read
    # (Trusting +35 & Honest +30) must be able to outweigh a sour history.
    score = random.randint(-70, 70)

    # 1. Evaluator General Disposition
    if "Trusting" in evaluator.visible_traits:
        score += 35
    elif "Paranoid" in evaluator.visible_traits:
        score -= 35
        
    if "Cynical" in evaluator.visible_traits:
        score -= 15
        
    # 2. Target Trustworthiness Vibe
    if "Honest" in target.visible_traits:
        score += 30
    elif "Deceitful" in target.visible_traits:
        score -= 30
        
    if "Just" in target.visible_traits:
        score += 15
    elif "Arbitrary" in target.visible_traits:
        score -= 15
        
    if "Loyal" in target.visible_traits:
        score += 20
    elif "Fickle" in target.visible_traits:
        score -= 15
        
    # 3. Relational Synergies
    if is_family:
        score += 25
        
    # Clamping
    return max(-100, min(100, score))


def calculate_fear(evaluator, target):
    score = 0
    
    # 1. Evaluator Vulnerability
    if "Craven" in evaluator.visible_traits:
        score += 25
    elif "Brave" in evaluator.visible_traits:
        score -= 25
        
    if "Paranoid" in evaluator.visible_traits:
        score += 15
        
    # 2. Target Threat Profile
    if "Wrathful" in target.visible_traits:
        score += 25
    elif "Brave" in target.visible_traits:
        score += 10
    elif "Craven" in target.visible_traits:
        score -= 20
        
    if "Calm" in target.visible_traits:
        score -= 15
        
    if "Sadistic" in target.hidden_traits:
        score += 30
        
    if "Strong" in target.physical_traits:
        score += 15
    elif "Frail" in target.physical_traits:
        score -= 15
        
    if "Giant" in target.physical_traits:
        score += 20
        
    if "Lunatic" in target.visible_traits or "Possessed" in target.visible_traits:
        score += 20
        
    if "Callous" in target.visible_traits or "Vengeful" in target.visible_traits:
        score += 15
    elif "Compassionate" in target.visible_traits or "Forgiving" in target.visible_traits:
        score -= 15
        
    # 3. Power / Title Differentials
    # Map title tiers to numerical ranks for comparison
    tier_ranks = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1, "Unlanded": 0, None: 0}
    eval_rank = tier_ranks.get(evaluator.title_tier, 0)
    target_rank = tier_ranks.get(target.title_tier, 0)
    
    if target_rank > eval_rank:
        score += 15
        
    if target.title_tier == "Emperor":
        score += 20
    elif target.title_tier == "King":
        score += 15
        
    # Clamping
    return max(-100, min(100, score))


if __name__ == "__main__":
    print("=== TURN 0 WORLD GENERATION DEMO ===")
    
    # Spawn two characters
    char_a = generate_character("King Arthur", 35, "Male", "King")
    char_b = generate_character("Queen Guinevere", 30, "Female", "King")
    char_c = generate_character("Princess Mary", 14, "Female", "Unlanded", is_noble=True)
    
    print("\n[Generated Characters]")
    print(char_a)
    print(char_b)
    print(char_c)
    
    print("\n[Relational Edges]")
    # Arthur -> Guinevere
    op_ab = calculate_opinion(char_a, char_b)
    attr_ab, mask_ab = calculate_attraction(char_a, char_b)
    print(f"{char_a.name} -> {char_b.name}: Opinion {op_ab} | Attraction {attr_ab}")
    
    # Arthur -> Mary (Minor)
    op_ac = calculate_opinion(char_a, char_c, is_family=True)
    attr_ac, mask_ac = calculate_attraction(char_a, char_c, is_closely_related=True)
    print(f"{char_a.name} -> {char_c.name}: Opinion {op_ac} | Attraction (True: {attr_ac}, Masked: {mask_ac})")
