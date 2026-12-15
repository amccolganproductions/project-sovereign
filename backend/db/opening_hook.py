"""THE OPENING HOOK -- eight fresh, native, wizard-aware Day-1 hooks made of
souls and places that EXIST, whose every assertion is already true in the graph,
backed by fresh 2-10d Deeds and known to both the lord and every seated
councillor.

EIGHT ARCHETYPES
    father_bastard   late-father secret child surfaces with a claim of blood
                     (SIRED + fresh Secret Child / concealment deed, birth_status
                     'bastard'). Choices: Hide & hush, Acknowledge & legitimise,
                     Deny & cast out.
    steward_skim     living Steward caught short in the accounts (fresh 4d
                     embezzlement deed + finance_state['audit_last'][tid]).
                     Lights up native dismiss_officer and press_case Matters.
    border_raid      neighbouring march riders ravaged outlying hamlets (fresh 3d
                     ravage_lands deed + raid_burn aftermath if v2 village exists
                     + banditry/unrest bump). Lights up patrol_road / raise_retinue
                     / grant_timber.
    exposed          fresh 2-7d hall affair or hall crime (intimacy / theft /
                     bribery / poison deed dated inside DEED_NEWS_DAYS + KNOWS_FACT
                     'secret' + KNOWS_DEED for lord AND every seated councillor).
                     Lights up native press_case vs hush_affair.
    wreck_or_cargo   coastal wreck (econ_state['wrecks'] -> native econ_claim_wreck
                     / econ_return_wreck) OR docked outland merchant offering
                     scarce winter stores (lifeline_offers -> buy_cargo).
    sanctuary        fresh 4d fatal quarrel by a kinsman/notable who fled into
                     church sanctuary (sanctuary_since_day + CaseNode + KNOWS_DEED
                     to lord & council -> native _adapt_sanctuary / pardon_case).
    liege_or_charter Day-1 King's Geld writ (finance_state['geld']['pending'] ->
                     native pay_geld) OR town charter petition (town_liberties +
                     petitions -> native answer_petition).
    feud             two seated officers in open enmity (IS_RIVAL both ways,
                     opinion <= -85, fresh 4d public slight/bribery deed,
                     KNOWS_DEED to lord + all seated councillors). Lights up
                     reconcile_officers / dismiss_officer / audit.

THE WHODUNNITS (crime-flow H, user 12-01 D2: "mostly whodunnits"; made true by
db/opening_crimes.py at write_facts; dealt HIDDEN and brought on Day 3 by the
one who found them, as the skim is)
    chest_short      coin gone from the treasury chest, opened with a secret key
    strongbox_forced a notable's strongbox forced in the night, one glimpse
    chamber_theft    a thing of value taken from the lord's own chamber
    Nothing this module writes names the doer: not the line, the facts, the
    meta or the cast.

RULES THAT BIND EVERY LINE HERE
    * DETERMINISTIC AND ISOLATED. Every draw comes from
      `random.Random(f"opening-hook:{player.id}...")` or a sub-stream of it.
      Not one draw is taken from the global stream.
    * LOVER PASS GUARD. `feud_options` never offers a pair that the NPC-lover
      pass could pick (`bond_rules.npc_lover_pair_ok` on the pre-force values).
    * THE LORD'S OWN SECRET IS NEVER A HOOK: a pair with the player in it is
      never eligible.
    * THE LINE IS A NOUN PHRASE starting with "the ", no trailing stop, and no
      "your", "you", "my", or "lord": it splices cleanly into every site.
    * NO CANNED VOICE. Everything here is factual metadata / UI narration.
"""
import datetime
import json
import os
import random

# Target ~100% real native hook whenever eligible (keeping fallback safe for
# tiny edge worlds and still respecting OPENING_HOOK_P = 0.0 overrides).
OPENING_HOOK_P = 1.0

# How many days the hook's line is the county's talk (from the world's start
# date). After that, or the moment it stops being true or is resolved,
# `live_issue` gives the county's own everyday line back.
HOOK_DAYS = 30

KINDS = (
    "father_bastard",
    "steward_skim",
    "border_raid",
    "exposed",
    "wreck_or_cargo",
    "sanctuary",
    "liege_or_charter",
    "feud",
    "chest_short",
    "strongbox_forced",
    "chamber_theft",
)

# Crime-flow D1 (user 12-01): the opening deals ONLY a crime, found by one
# discoverer and brought to the lord on Day 3. The other kinds' code stays (W6
# and later may deal them) but plan() never picks them.
# Crime-flow H (user 12-01 D2: "mostly whodunnits"): three crimes nobody can
# name the doer of (db/opening_crimes.py makes them at the forge), and the
# known-culprit steward skim as one option, by CRIME_WEIGHTS.
WHODUNNIT_KINDS = ("chest_short", "strongbox_forced", "chamber_theft")
CRIME_KINDS = WHODUNNIT_KINDS + ("steward_skim",)
CRIME_WEIGHTS = {"chest_short": 35, "strongbox_forced": 25, "chamber_theft": 25,
                 "steward_skim": 15}

# Forced opinions run from -85 to -100, past the writers' -80 line, so the edge
# is written and the enrichment payload's own strict `< -80` sweep agrees.
FEUD_FORCED_OPINION = (85, 100)      # magnitudes; the stored value is negative
ORGANIC_LINE = -80                   # insert_into_db writes IS_RIVAL at <= -80 mutual
ADULT_AGE = 16                       # council_session.ADULT_AGE

# The three traits a secret PAIR is dealt for (population_engine._TWO_WAY_TRAITS).
_TRAIT_PHRASE = {
    "Adulterer": "adulterous affair",
    "Incestuous": "forbidden bed between close kin",
}
_DEFAULT_PHRASE = "forbidden bond"

# Who stands first when a pair is named: the great offices in chair order
# (council_session.CHAIR_ORDER, pinned by opening_hook_probe).
SEAT_ORDER = ("Chancellor", "Steward", "Marshal", "Spymaster")

# The `via` of the lord's KNOWS_FACT / KNOWS_NAME edges: not 'seeded', so the
# boot's repair_placeholder_leak (which eats seeded name edges) never touches it.
VIA = "opening"

_TITLES = {
    "father_bastard": "A secret child of the late house",
    "steward_skim": "Coin missing from the chest",
    "border_raid": "Smoke on the marches",
    "exposed": "Scandal in the hall",
    "wreck_or_cargo": "A ship's cargo in winter",
    "sanctuary": "Blood and sanctuary",
    "liege_or_charter": "A demand under seal",
    "feud": "Rivals at the council table",
    "chest_short": "Coin gone from the chest",
    "strongbox_forced": "A strongbox forced in the night",
    "chamber_theft": "A theft from the high chamber",
}

_CRIME_TRAIT_MAP = {
    "Thief": ("theft", "pilfering silver from the hall"),
    "Embezzler": ("bribery", "taking bribes over the accounts"),
    "Murderer": ("poison", "poisoning a rival in the hall"),
    "Schemer": ("bribery", "bribing servants to spy on the hall"),
}

_SKIM_RANGES = {
    "poor": (180, 320),
    "modest": (360, 600),
    "prosperous": (600, 960),
    "rich": (960, 1440),
}

_HUSH_RANGES = {
    "poor": (120, 200),
    "modest": (200, 360),
    "prosperous": (360, 560),
    "rich": (480, 720),
}

_GELD_DEFAULTS = {
    "poor": 240,
    "modest": 420,
    "prosperous": 660,
    "rich": 960,
}


# --- small formatting helpers ---------------------------------------------------

def _fmt_lsd(pence):
    pence = max(0, int(pence or 0))
    try:
        from db import finance_model as fm
        return fm.fmt_lsd(pence)
    except Exception:
        pounds, rem = divmod(pence, 240)
        shillings, d = divmod(rem, 12)
        parts = []
        if pounds:
            parts.append(f"£{pounds}")
        if shillings:
            parts.append(f"{shillings}s")
        if d or not parts:
            parts.append(f"{d}d")
        return " ".join(parts)


def _cargo_unit_d(good="grain_sack"):
    """Exact lifeline unit price from cogs._lifeline_unit_d so facts, card,
    IF CARRIED, and accept_lifeline() always agree to the penny."""
    try:
        from db import cogs
        return max(1, int(cogs._lifeline_unit_d(good)))
    except Exception:
        return 20


def _date_words(d):
    try:
        if isinstance(d, int):
            d = datetime.date.fromordinal(d)
        elif isinstance(d, datetime.datetime):
            d = d.date()
        return f"{d.day} {d.strftime('%B')} {d.year}"
    except Exception:
        return ""


def _default_title(kind, meta=None):
    meta = meta or {}
    if kind == "wreck_or_cargo":
        return ("A wrecked cog on the shore" if meta.get("variant") == "wreck"
                else "An outland merchant's winter cargo")
    if kind == "liege_or_charter":
        return ("The king's geld" if meta.get("variant") == "geld"
                else "The town's petition for a charter")
    return _TITLES.get(kind, "A matter before the hall")


def _wizard_signals(realm, player, params=None):
    """Extract wizard dials safely; works identically when params is None."""
    p = params or getattr(realm, "wizard_params", None) or getattr(realm, "params", None)
    pl = getattr(p, "player", None) if p is not None else None
    traits = set(getattr(pl, "traits", None) or getattr(player, "visible_traits", None)
                 or getattr(player, "traits", None) or [])
    return {
        "family_preset": str(getattr(pl, "family_preset", "random") or "random").lower(),
        "starting_wealth": str(getattr(pl, "starting_wealth", "modest") or "modest").lower(),
        "scandal_level": str(getattr(pl, "scandal_level", "ordinary") or "ordinary").lower(),
        "ruler_tier": str(getattr(pl, "ruler_tier", "Count") or "Count"),
        "religion_id": str(getattr(pl, "religion_id", "") or ""),
        "realm_religion_id": str(getattr(pl, "realm_religion_id", "random") or "random"),
        "secret_religion_id": str(getattr(pl, "secret_religion_id", "") or ""),
        "traits": traits,
        "has_params": pl is not None,
    }


# --- who is eligible ------------------------------------------------------------

def _entries(realm):
    return list(getattr(realm, "characters", None) or [])


def _adult(c):
    return (getattr(c, "age", 0) or 0) >= ADULT_AGE


def _alive(c):
    return not getattr(c, "gen_dead", False)


def _seat_rank(seat):
    return SEAT_ORDER.index(seat) if seat in SEAT_ORDER else len(SEAT_ORDER)


def board(realm, player_id, seat_titles):
    """The lord's council, [(char, seat)] in the order a pair is named: souls
    whose `council_of` is the lord, alive, of age, and who hold a councillor's
    office (the court retinue -- jester, cupbearer -- sits no seat)."""
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player_id or not _alive(c) or not _adult(c):
            continue
        if getattr(c, "council_of", None) != player_id:
            continue
        seat = next((r for r in (getattr(c, "roles", None) or [])
                     if r in seat_titles), None)
        if seat is None and e.get("role") in seat_titles:
            seat = e.get("role")
        if seat is None:
            continue
        out.append((c, seat))
    out.sort(key=lambda t: (_seat_rank(t[1]), str(t[1]), t[0].id))
    return out


def hall_ids(realm, player_id):
    """The souls of the lord's OWN hall: his council and court (anyone whose
    `council_of` is him) and his direct kin (entries hung off him), the living
    only."""
    ids = set()
    for e in _entries(realm):
        c = e["char"]
        if c.id == player_id or not _alive(c):
            continue
        anchor = e.get("relative_to")
        if getattr(c, "council_of", None) == player_id or (
                anchor is not None and getattr(anchor, "id", None) == player_id):
            ids.add(c.id)
    return ids


def lover_pick_candidates(a, b, lover_test=None):
    """True when the NPC-lover pass could pick this pair, on the values as they
    stand NOW: `bond_rules.npc_lover_pair_ok`."""
    if lover_test is None:
        from db.bond_rules import npc_lover_pair_ok as lover_test
    a_att, b_att = (getattr(a, "attractions", None) or {}), (getattr(b, "attractions", None) or {})
    a_op, b_op = (getattr(a, "opinions", None) or {}), (getattr(b, "opinions", None) or {})
    return bool(lover_test(a, b, a_att.get(b.id, 0), b_att.get(a.id, 0),
                           a_op.get(b.id, 0), b_op.get(a.id, 0)))


def feud_options(realm, player, spouse_pairs, seat_titles, lover_test=None):
    """Every pair of councillors a feud could be made of, coldest first."""
    secret = {frozenset((p[0], p[1])) for p in
              (getattr(realm, "secret_pairs", None) or [])}
    spouses = {frozenset(p) for p in (spouse_pairs or [])}
    seats = board(realm, player.id, seat_titles)
    out = []
    for i, (a, sa) in enumerate(seats):
        for b, sb in seats[i + 1:]:
            key = frozenset((a.id, b.id))
            if key in secret or key in spouses:
                continue
            if lover_pick_candidates(a, b, lover_test):
                continue
            oa = (getattr(a, "opinions", None) or {}).get(b.id, 0)
            ob = (getattr(b, "opinions", None) or {}).get(a.id, 0)
            out.append({"a": a, "sa": sa, "b": b, "sb": sb, "sum": oa + ob,
                        "organic": oa <= ORGANIC_LINE and ob <= ORGANIC_LINE})
    out.sort(key=lambda o: (o["sum"], o["a"].id, o["b"].id))
    return out


def exposed_options(realm, player, seat_titles):
    """Every secret pair a scandal could be made of: the player is not in it,
    both are living adults, and at least one is in the lord's own hall.
    Pairs wholly inside the hall come first."""
    hall = hall_ids(realm, player.id)
    by_id = {e["char"].id: e["char"] for e in _entries(realm)}
    seats = {c.id: s for c, s in board(realm, player.id, seat_titles)}
    out = []
    for pair in (getattr(realm, "secret_pairs", None) or []):
        a_id, b_id, trait = pair[0], pair[1], pair[2]
        if player.id in (a_id, b_id):
            continue
        a, b = by_id.get(a_id), by_id.get(b_id)
        if a is None or b is None:
            continue
        if not (_alive(a) and _alive(b) and _adult(a) and _adult(b)):
            continue
        inn = (a_id in hall) + (b_id in hall)
        if not inn:
            continue
        out.append({"a": a, "sa": seats.get(a_id), "b": b, "sb": seats.get(b_id),
                    "trait": trait, "in_hall": inn})
    out.sort(key=lambda o: (-o["in_hall"], o["a"].id, o["b"].id))
    return out


def _exposed_crime_options(realm, player, seat_titles):
    """Fallback for `exposed` when no secret pair exists: a living adult in the
    hall who already carries a hidden crime trait."""
    hall = hall_ids(realm, player.id)
    seats = {c.id: s for c, s in board(realm, player.id, seat_titles)}
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id or c.id not in hall or not _alive(c) or not _adult(c):
            continue
        hid = list(getattr(c, "hidden_traits", None) or [])
        for ht in hid:
            if ht in _CRIME_TRAIT_MAP:
                ck, phrase = _CRIME_TRAIT_MAP[ht]
                out.append({"a": c, "sa": seats.get(c.id), "trait": ht,
                            "crime": ck, "phrase": phrase})
                break
    out.sort(key=lambda o: (0 if o["sa"] else 1, o["a"].id))
    return out


def _player_father_info(realm, player):
    """(living_father_exists, dead_father_char_or_None)."""
    living = False
    dead_father = None
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id:
            continue
        rel = str(e.get("relation") or "").strip().lower()
        anchor = e.get("relative_to")
        # The forge adds him as "Father" (population_engine.generate_family); "parent"
        # stays for a realm that says it so. Matching only "parent" never saw a living
        # father, so father_bastard was open in every world (batch-1129b).
        if rel in ("father", "parent") and anchor is not None \
                and getattr(anchor, "id", None) == player.id:
            if str(getattr(c, "gender", "") or "").strip().lower() == "male":
                if _alive(c):
                    living = True
                elif dead_father is None:
                    dead_father = c
    return living, dead_father


def father_bastard_options(realm, player, spouse_pairs, seat_titles, sig=None):
    """Candidates for `father_bastard`: requires no living father of the player,
    and at least one living adult soul who is not already direct kin/spouse/lover
    of the player."""
    living_father, dead_father = _player_father_info(realm, player)
    if living_father:
        return []
    sig = sig or _wizard_signals(realm, player)
    # Require either dead father, orphan/widowed preset, or an explicit realm with
    # adults outside direct kin.
    spouses = {c for p in (spouse_pairs or []) for c in p}
    secret_with_player = {
        p[1] if p[0] == player.id else p[0]
        for p in (getattr(realm, "secret_pairs", None) or [])
        if player.id in (p[0], p[1])
    }
    direct_kin = set()
    for e in _entries(realm):
        anchor = e.get("relative_to")
        if anchor is not None and getattr(anchor, "id", None) == player.id:
            direct_kin.add(e["char"].id)
    seated_ids = {c.id for c, _s in board(realm, player.id, seat_titles)}
    hall = hall_ids(realm, player.id)
    p_age = int(getattr(player, "age", 25) or 25)
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id or not _alive(c) or not _adult(c):
            continue
        if c.id in direct_kin or c.id in spouses or c.id in secret_with_player:
            continue
        age = int(getattr(c, "age", 22) or 22)
        if age > p_age + 15:
            continue
        # Prefer court/non-councillor souls so we don't turn a seated officer
        # unless no other candidate exists.
        rank = (0 if (c.id in hall and c.id not in seated_ids)
                else 1 if c.id not in seated_ids
                else 2)
        out.append({"child": c, "father": dead_father, "rank": rank,
                    "seat": None})
    out.sort(key=lambda o: (o["rank"], abs(int(getattr(o["child"], "age", 22) or 22) - p_age),
                            o["child"].id))
    return out


def steward_skim_options(realm, player, seat_titles):
    """Living adult Steward seated on the lord's council."""
    return [{"steward": c, "seat": s}
            for c, s in board(realm, player.id, seat_titles)
            if str(s).lower() == "steward"]


def chest_short_options(realm, player, seat_titles):
    """The chest's count needs its counter: a living adult Chancellor seated on
    the lord's council (he finds it; the thief, the key and the chest are the
    graph's, found at write_facts by db/opening_crimes.py)."""
    return [{"chancellor": c, "seat": s}
            for c, s in board(realm, player.id, seat_titles)
            if str(s).lower() == "chancellor"]


def strongbox_forced_options(realm, player, seat_titles, spouse_pairs=()):
    """A notable of the lord's own hall whose strongbox may be forced: his
    seated councillors first, then his adult kin - never the lord, never his
    spouse (she sleeps at his side). The box, the thief and the witness are
    the graph's (db/opening_crimes.py), which may pass to another notable."""
    hall = hall_ids(realm, player.id)
    wed = {x for p in (spouse_pairs or ()) if player.id in p for x in p}
    seats = {c.id: s for c, s in board(realm, player.id, seat_titles)}
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id or c.id in wed or c.id not in hall or not _alive(c) or not _adult(c):
            continue
        out.append({"victim": c, "seat": seats.get(c.id), "rank": 0 if c.id in seats else 1})
    out.sort(key=lambda o: (o["rank"], _seat_rank(o["seat"]), o["victim"].id))
    return out


def chamber_theft_options(realm, player, seat_titles):
    """The lord's own chamber: every lord has one. Its pieces (the chamber, his
    page, the thing, the thief) are the graph's, found at write_facts."""
    return [{"lord": player}]


def border_raid_options(realm, player, seat_titles):
    """Living adult external lord/noble outside the lord's own hall."""
    hall = hall_ids(realm, player.id)
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id or c.id in hall or not _alive(c) or not _adult(c):
            continue
        roles = [str(r).lower() for r in (getattr(c, "roles", None) or [])]
        role_hint = str(e.get("role") or "").lower()
        is_ruler = any(r in ("count", "duke", "king", "baron", "lord", "marshal")
                       for r in roles + [role_hint])
        out.append({"raider": c, "rank": 0 if is_ruler else 1})
    out.sort(key=lambda o: (o["rank"], o["raider"].id))
    return out


def _player_county_title(realm):
    """(holds_a_county, capital_id or None). The forge's `choose` runs BEFORE
    build_world sets title_player's capital_id (population_engine run_pipeline):
    the title is known, its county is not yet. The capital is resolved after the
    map exists - stamp_county from the title, write_facts from the graph - so a
    county title is enough to be eligible (it never was before: two kinds of
    eight could not be dealt in a real forge, batch-1129b)."""
    t = next((t for t in getattr(realm, "titles", []) or []
              if t.get("id") == "title_player"), None)
    return t is not None, ((t or {}).get("capital_id") or None)


def wreck_or_cargo_options(realm, player, seat_titles):
    """Eligible whenever the player holds a county (its capital may come later)."""
    held, cap = _player_county_title(realm)
    return [{"capital_id": cap}] if held else []


def sanctuary_options(realm, player, seat_titles):
    """A living adult soul (non-councillor preferred) who can take church sanctuary."""
    hall = hall_ids(realm, player.id)
    seated_ids = {c.id for c, _s in board(realm, player.id, seat_titles)}
    out = []
    for e in _entries(realm):
        c = e["char"]
        if c.id == player.id or not _alive(c) or not _adult(c):
            continue
        if c.id in seated_ids:
            continue
        rel = str(e.get("relation") or "").strip().lower()
        anchor = e.get("relative_to")
        mine = anchor is not None and getattr(anchor, "id", None) == player.id
        # Prefer kin or courtier under the lord's roof (higher emotional stakes):
        # HIS kin - the liege's family carries the same labels (generate_family)
        rank = (0 if mine and rel in ("sibling", "cousin", "child")
                else 1 if c.id in hall
                else 2)
        out.append({"fugitive": c, "rank": rank, "in_hall": c.id in hall})
    out.sort(key=lambda o: (o["rank"], o["fugitive"].id))
    return out


def liege_or_charter_options(realm, player, seat_titles, sig=None):
    """Eligible whenever the player holds a county (its capital may come later)."""
    held, cap = _player_county_title(realm)
    if not held:
        return []
    sig = sig or _wizard_signals(realm, player)
    tier = sig.get("ruler_tier") or "Count"
    variant = "geld" if tier in ("Count", "Duke") else "charter"
    if sig.get("starting_wealth") in ("prosperous", "rich") and tier == "Count":
        # Both are natural; tie-break deterministically in plan()
        variant = "either"
    return [{"capital_id": cap, "variant": variant}]


# --- the line -------------------------------------------------------------------

def _who(name, seat, first):
    """"Godric, the marshal," for the first of a pair (the comma closes the
    apposition before "and"), "Edith, the steward" for the last (the line's own
    comma follows), the bare name for a soul with no seat."""
    if not seat:
        return name
    return f"{name}, the {str(seat).lower()}" + ("," if first else "")


def describe(kind, a_name="", b_name="", sa=None, sb=None, trait=None, meta=None):
    """The hook's line: a noun phrase, no trailing stop, no 'your'/'you'/'my'/'lord'.

    Spliced after a preposition or a colon in a dozen places, so it must stand
    as an object of 'the matter of' and as the whole answer to 'a trouble
    hangs over the county:'. Opens on 'the '."""
    meta = meta or {}
    if kind == "feud":
        a, b = _who(a_name, sa, True), _who(b_name, sb, False)
        return f"the open enmity between {a} and {b}, which has begun to split the board"
    if kind == "exposed":
        if b_name:
            a, b = _who(a_name, sa, True), _who(b_name, sb, False)
            phrase = _TRAIT_PHRASE.get(trait, _DEFAULT_PHRASE)
            return (f"the exposure of {a} and {b}, whose {phrase} is now known to "
                    f"the whole hall, and what is to be done about it")
        a = _who(a_name, sa, False)
        crime_phrase = str(meta.get("phrase") or "wrongdoing within the hall")
        return (f"the exposure of {a}, accused of {crime_phrase}, "
                f"and what is to be done about it")
    if kind == "father_bastard":
        a = _who(a_name, sa, False)
        father = str(meta.get("father_name") or "").strip()
        if father:
            return (f"the claim of {a}, newly revealed as an unacknowledged bastard "
                    f"of the late {father}, and what is to be done about it")
        return (f"the claim of {a}, newly revealed as an unacknowledged bastard "
                f"of the house, and what is to be done about it")
    if kind == "steward_skim":
        a = _who(a_name, sa or "Steward", False)
        amt = _fmt_lsd(int(meta.get("pence") or 360))
        return (f"the shortfall in the accounts laid at the door of {a}, "
                f"where {amt} stands missing from the chest")
    if kind == "border_raid":
        who = a_name or "a neighbouring march"
        return (f"the border raid out of {who}'s marches, which left cottages "
                f"burned and folk homeless in the outlying hamlets")
    if kind == "wreck_or_cargo":
        if meta.get("variant") == "wreck":
            return ("the wreck of a foreign cog cast ashore along the coast, "
                    "with wine and cloth waiting on the shingle")
        return ("the arrival of an outland merchant captain offering winter "
                "stores of grain and salt before the roads close")
    if kind == "sanctuary":
        who = a_name or "a fugitive"
        return (f"the flight of {who} into church sanctuary after a fatal quarrel, "
                f"with the parish waiting on the bench's word")
    if kind == "liege_or_charter":
        if meta.get("variant") == "geld":
            amt = _fmt_lsd(int(meta.get("geld_pence") or 420))
            return (f"the royal geld writ demanding {amt} from the county chest "
                    f"before the month closes")
        return ("the townsmen's petition for a market charter, backed by silver "
                "from the leading burgesses")
    # crime-flow H, the whodunnits: what was found, never who did it
    if kind == "chest_short":
        amt = _fmt_lsd(int(meta.get("pence") or 360))
        return (f"the {amt} found gone from the treasury chest, taken by a hand "
                f"no one has yet named")
    if kind == "strongbox_forced":
        who = _who(a_name, sa, False) if a_name else "a notable of the keep"
        return (f"the strongbox of {who}, forced open in the night by a hand no one "
                f"has yet named")
    if kind == "chamber_theft":
        what = str(meta.get("item_name") or "a thing of value")
        what = what[:1].lower() + what[1:]
        return (f"the theft of {what} from the high chamber of the keep, by a hand "
                f"no one has yet named")
    return ""


def trait_phrase(trait):
    return _TRAIT_PHRASE.get(trait, _DEFAULT_PHRASE)


# --- the choice -----------------------------------------------------------------

def _weighted_choice(rng, weighted):
    """Deterministic weighted pick from [(kind, weight), ...]."""
    total = sum(w for _k, w in weighted)
    if total <= 0:
        return weighted[0][0]
    pick = rng.random() * total
    acc = 0.0
    for k, w in weighted:
        acc += w
        if pick <= acc:
            return k
    return weighted[-1][0]


def _kind_weight(kind, sig, opts_map):
    """Wizard-aware weight for an eligible hook kind."""
    fp = sig["family_preset"]
    wealth = sig["starting_wealth"]
    scandal = sig["scandal_level"]
    tier = sig["ruler_tier"]
    traits = sig["traits"]
    rel_conflict = bool(sig["secret_religion_id"]) or (
        sig["realm_religion_id"] not in ("", "random")
        and sig["religion_id"]
        and sig["realm_religion_id"] != sig["religion_id"]
    )
    if kind == "father_bastard":
        has_dead_father = any(o.get("father") is not None for o in opts_map[kind])
        if fp in ("orphan", "widowed_with_heir") or has_dead_father:
            return 4.0
        return 1.4
    if kind == "steward_skim":
        return 3.8 if wealth in ("poor", "modest") else 1.5
    if kind == "border_raid":
        return 3.5 if wealth == "poor" else 1.8
    if kind == "exposed":
        if scandal == "lurid":
            return 4.5
        if scandal == "sleepy":
            return 0.7
        return 2.0
    if kind == "wreck_or_cargo":
        if wealth in ("prosperous", "rich"):
            return 3.8
        if wealth == "poor":
            return 0.6
        return 1.4
    if kind == "sanctuary":
        if rel_conflict or "Zealous" in traits:
            return 3.8
        return 1.6
    if kind == "liege_or_charter":
        if tier in ("Count", "Duke") or wealth in ("prosperous", "rich"):
            return 3.4
        return 1.5
    if kind == "feud":
        has_organic = any(o.get("organic") for o in opts_map[kind])
        return 2.2 if has_organic else 1.4
    return 1.0


def plan(realm, player, spouse_pairs, seat_titles, lover_test=None, params=None):
    """PURE. What this world's hook is, and nothing written.

    Returns {"eligible": [kinds], "roll": float, "kind": kind | None,
    "hook": dict | None, "options": {kind: count}}.
    Every draw comes from `random.Random(f"opening-hook:{pid}...")`."""
    pid = player.id
    sig = _wizard_signals(realm, player, params)
    roll = random.Random(f"opening-hook:{pid}").random()

    feuds = feud_options(realm, player, spouse_pairs, seat_titles, lover_test)
    exposed_pairs = exposed_options(realm, player, seat_titles)
    exposed_crimes = [] if exposed_pairs else _exposed_crime_options(realm, player, seat_titles)
    exposeds = exposed_pairs or exposed_crimes
    bastards = father_bastard_options(realm, player, spouse_pairs, seat_titles, sig)
    stewards = steward_skim_options(realm, player, seat_titles)
    raids = border_raid_options(realm, player, seat_titles)
    wrecks = wreck_or_cargo_options(realm, player, seat_titles)
    sanctuaries = sanctuary_options(realm, player, seat_titles)
    charters = liege_or_charter_options(realm, player, seat_titles, sig)
    chests = chest_short_options(realm, player, seat_titles)
    boxes = strongbox_forced_options(realm, player, seat_titles, spouse_pairs)
    chambers = chamber_theft_options(realm, player, seat_titles)

    opts_map = {
        "father_bastard": bastards,
        "steward_skim": stewards,
        "border_raid": raids,
        "exposed": exposeds,
        "wreck_or_cargo": wrecks,
        "sanctuary": sanctuaries,
        "liege_or_charter": charters,
        "feud": feuds,
        "chest_short": chests,
        "strongbox_forced": boxes,
        "chamber_theft": chambers,
    }
    # steward_skim needs its discoverer: a living seated Chancellor who is not
    # the steward (board() already excludes the lord). No chancellor, no skim.
    if stewards:
        _st_ids = {o["steward"].id for o in stewards}
        if not any(str(s).lower() == "chancellor" and c.id not in _st_ids
                   for c, s in board(realm, pid, seat_titles)):
            stewards = []
            opts_map["steward_skim"] = []
    eligible = [k for k in KINDS if opts_map[k] and k in CRIME_KINDS]
    out = {
        "eligible": eligible,
        "roll": roll,
        "kind": None,
        "hook": None,
        "options": {k: len(opts_map[k]) for k in KINDS},
    }
    # PROBE-ONLY (crime_flow_scenario --kind): a forced opening crime kind (whodunnit or steward_skim),
    # when eligible. Unset in play.
    forced = os.environ.get("SOVEREIGN_OPENING_KIND") or ""
    if forced in eligible:
        roll = out["roll"] = 0.0
    if not eligible or roll >= OPENING_HOOK_P:
        return out

    weighted = [(k, CRIME_WEIGHTS.get(k) or _kind_weight(k, sig, opts_map)) for k in eligible]
    kind = (forced if forced in eligible
            else _weighted_choice(random.Random(f"opening-hook:{pid}:kind"), weighted))
    out["kind"] = kind

    wealth = sig["starting_wealth"]
    if kind in WHODUNNIT_KINDS:
        # Crime-flow H: the plan names only who FINDS it (or whose it was); the
        # doer is the graph's, chosen at write_facts, and is never in the cast.
        meta, chars, seats, cast = {}, (), (), []
        if kind == "chest_short":
            pick = chests[0]
            ch = pick["chancellor"]
            slo, shi = _SKIM_RANGES.get(wealth, (360, 600))
            pence = random.Random(f"opening-hook:{pid}:chest").randint(slo, shi)
            meta = {"discoverer_id": ch.id, "discoverer_name": ch.name, "seat": pick["seat"],
                    "pence": max(120, (pence // 12) * 12)}
            chars, seats = (ch,), (pick["seat"],)
            cast = [{"id": ch.id, "role": "discoverer"}]
        elif kind == "strongbox_forced":
            top_rank = boxes[0]["rank"]
            pool = [o for o in boxes if o["rank"] == top_rank][:6]
            pick = random.Random(f"opening-hook:{pid}:strongbox").choice(pool)
            v = pick["victim"]
            meta = {"victim_id": v.id, "victim_name": v.name, "seat": pick["seat"] or ""}
            chars, seats = (v,), (pick["seat"],)
            cast = [{"id": v.id, "role": "victim"}]
        out["hook"] = {
            "kind": kind, "title": _default_title(kind, meta),
            "chars": chars, "seats": seats, "cast": cast,
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe(kind, meta.get("victim_name") or "", sa=meta.get("seat") or None,
                             meta=meta),
        }
    elif kind == "feud":
        organic = [o for o in feuds if o["organic"]]
        coldest = [o for o in feuds if o["sum"] == feuds[0]["sum"]]
        pool = organic or coldest
        pick = random.Random(f"opening-hook:{pid}:feud").choice(pool)
        a, b = pick["a"], pick["b"]
        frc = random.Random(f"opening-hook:{pid}:force")
        lo, hi = FEUD_FORCED_OPINION
        va, vb = -frc.randint(lo, hi), -frc.randint(lo, hi)
        meta = {"a_seat": pick["sa"], "b_seat": pick["sb"],
                "a_name": a.name, "b_name": b.name}
        out["hook"] = {
            "kind": "feud", "title": _default_title("feud", meta),
            "chars": (a, b), "seats": (pick["sa"], pick["sb"]),
            "cast": [{"id": a.id, "role": "a"}, {"id": b.id, "role": "b"}],
            "trait": None, "organic": bool(pick["organic"]),
            "forced": {} if pick["organic"] else {a.id: va, b.id: vb},
            "meta": meta,
            "line": describe("feud", a.name, b.name, pick["sa"], pick["sb"]),
        }
    elif kind == "exposed":
        if exposed_pairs:
            best = exposed_pairs[0]["in_hall"]
            pool = [o for o in exposed_pairs if o["in_hall"] == best]
            pick = random.Random(f"opening-hook:{pid}:exposed").choice(pool)
            a, b = pick["a"], pick["b"]
            meta = {"variant": "pair", "a_name": a.name, "b_name": b.name,
                    "a_seat": pick["sa"], "b_seat": pick["sb"], "trait": pick["trait"]}
            out["hook"] = {
                "kind": "exposed", "title": _default_title("exposed", meta),
                "chars": (a, b), "seats": (pick["sa"], pick["sb"]),
                "cast": [{"id": a.id, "role": "a"}, {"id": b.id, "role": "b"}],
                "trait": pick["trait"], "organic": False, "forced": {},
                "meta": meta,
                "line": describe("exposed", a.name, b.name, pick["sa"], pick["sb"],
                                 pick["trait"]),
            }
        else:
            pick = random.Random(f"opening-hook:{pid}:exposed").choice(exposed_crimes[:4])
            a = pick["a"]
            meta = {"variant": "crime", "a_name": a.name, "a_seat": pick["sa"],
                    "crime": pick["crime"], "phrase": pick["phrase"], "trait": pick["trait"]}
            out["hook"] = {
                "kind": "exposed", "title": _default_title("exposed", meta),
                "chars": (a,), "seats": (pick["sa"],),
                "cast": [{"id": a.id, "role": "a"}],
                "trait": pick["trait"], "organic": False, "forced": {},
                "meta": meta,
                "line": describe("exposed", a.name, "", pick["sa"], None,
                                 pick["trait"], meta=meta),
            }
    elif kind == "father_bastard":
        top_rank = bastards[0]["rank"]
        pool = [o for o in bastards if o["rank"] == top_rank][:5]
        pick = random.Random(f"opening-hook:{pid}:bastard").choice(pool)
        child = pick["child"]
        father = pick["father"]
        hlo, hhi = _HUSH_RANGES.get(wealth, (200, 360))
        hush_pence = random.Random(f"opening-hook:{pid}:bastard_coin").randint(hlo, hhi)
        hush_pence = max(60, (hush_pence // 12) * 12)
        meta = {
            "bastard_id": child.id,
            "bastard_name": child.name,
            "father_id": father.id if father is not None else "",
            "father_name": father.name if father is not None else "",
            "hush_pence": hush_pence,
        }
        out["hook"] = {
            "kind": "father_bastard", "title": _default_title("father_bastard", meta),
            "chars": (child,), "seats": (None,),
            "cast": [{"id": child.id, "role": "a"}],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("father_bastard", child.name, meta=meta),
        }
    elif kind == "steward_skim":
        pick = stewards[0]
        st = pick["steward"]
        slo, shi = _SKIM_RANGES.get(wealth, (360, 600))
        pence = random.Random(f"opening-hook:{pid}:skim").randint(slo, shi)
        pence = max(120, (pence // 12) * 12)
        meta = {"steward_id": st.id, "steward_name": st.name,
                "seat": pick["seat"], "pence": pence}
        out["hook"] = {
            "kind": "steward_skim", "title": _default_title("steward_skim", meta),
            "chars": (st,), "seats": (pick["seat"],),
            "cast": [{"id": st.id, "role": "a"}],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("steward_skim", st.name, sa=pick["seat"], meta=meta),
        }
    elif kind == "border_raid":
        top_rank = raids[0]["rank"]
        pool = [o for o in raids if o["rank"] == top_rank][:6]
        pick = random.Random(f"opening-hook:{pid}:raid").choice(pool)
        raider = pick["raider"]
        meta = {"raider_id": raider.id, "raider_name": raider.name}
        out["hook"] = {
            "kind": "border_raid", "title": _default_title("border_raid", meta),
            "chars": (raider,), "seats": (None,),
            "cast": [{"id": raider.id, "role": "a"}],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("border_raid", raider.name, meta=meta),
        }
    elif kind == "wreck_or_cargo":
        variant = random.Random(f"opening-hook:{pid}:wreck").choice(("wreck", "cargo"))
        unit_d = _cargo_unit_d("grain_sack")
        meta = {"variant": variant, "good": "grain_sack", "units": 16, "unit_d": unit_d}
        out["hook"] = {
            "kind": "wreck_or_cargo", "title": _default_title("wreck_or_cargo", meta),
            "chars": (), "seats": (),
            "cast": [],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("wreck_or_cargo", meta=meta),
        }
    elif kind == "sanctuary":
        top_rank = sanctuaries[0]["rank"]
        pool = [o for o in sanctuaries if o["rank"] == top_rank][:6]
        pick = random.Random(f"opening-hook:{pid}:sanctuary").choice(pool)
        fug = pick["fugitive"]
        meta = {"fugitive_id": fug.id, "fugitive_name": fug.name,
                "in_hall": bool(pick["in_hall"])}
        out["hook"] = {
            "kind": "sanctuary", "title": _default_title("sanctuary", meta),
            "chars": (fug,), "seats": (None,),
            "cast": [{"id": fug.id, "role": "a"}],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("sanctuary", fug.name, meta=meta),
        }
    elif kind == "liege_or_charter":
        opt = charters[0]
        if opt["variant"] == "either":
            variant = random.Random(f"opening-hook:{pid}:charter").choice(("geld", "charter"))
        else:
            variant = opt["variant"]
        geld_pence = _GELD_DEFAULTS.get(wealth, 420)
        meta = {"variant": variant, "geld_pence": geld_pence}
        out["hook"] = {
            "kind": "liege_or_charter", "title": _default_title("liege_or_charter", meta),
            "chars": (), "seats": (),
            "cast": [],
            "trait": None, "organic": False, "forced": {},
            "meta": meta,
            "line": describe("liege_or_charter", meta=meta),
        }
    return out


def apply_feud(realm, hook, relationships_map=None):
    """Force a feud into the forge's in-memory web, BEFORE enrichment reads it."""
    a, b = hook["chars"]
    for owner, other in ((a, b), (b, a)):
        forced = hook["forced"].get(owner.id)
        ops = getattr(owner, "opinions", None)
        if ops is None:
            ops = owner.opinions = {}
        if forced is not None:
            ops[other.id] = min(ops.get(other.id, 0), forced)
        for row in (relationships_map or {}).get(owner.id, []) or []:
            if row["char"].id == other.id:
                row["opinion"] = ops.get(other.id, row.get("opinion", 0))
                row["is_rival"] = True
                row["met"] = True
    met = getattr(realm, "gen_met", None)
    if met is not None:
        met.add(frozenset((a.id, b.id)))


def _say(msg):
    """print() that a console unable to encode a soul's name cannot turn into an
    exception."""
    try:
        print(msg)
    except Exception:
        try:
            print(msg.encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass


def choose(realm, player, spouse_pairs, seat_titles, relationships_map=None,
           lover_test=None, params=None):
    """Plan this world's hook, force what a feud needs, remember it on the
    realm (`realm.opening_hook`, None for a plain county line) and say so."""
    p = plan(realm, player, spouse_pairs, seat_titles, lover_test, params=params)
    hook = p["hook"]
    realm.opening_hook = None
    realm.opening_hook_plan = {"eligible": p["eligible"], "roll": p["roll"],
                               "kind": p["kind"], "options": p["options"]}
    _say(f"   * opening hook: eligible={p['eligible'] or 'none'} "
         f"pairs={p['options']} secret_pairs="
         f"{len(getattr(realm, 'secret_pairs', None) or [])} "
         f"roll={p['roll']:.3f} (p={OPENING_HOOK_P}) -> {p['kind'] or 'the county line'}")
    if not hook:
        return None
    if hook["kind"] == "feud":
        apply_feud(realm, hook, relationships_map)
    realm.opening_hook = hook
    if hook["kind"] == "feud":
        how = ("organic, nothing forced" if hook["organic"]
               else f"forced to {sorted(hook['forced'].values())}")
        _say(f"      * feud: {hook['chars'][0].name} <-> {hook['chars'][1].name} ({how})")
    elif hook["kind"] == "exposed" and len(hook["chars"]) == 2:
        _say(f"      * exposed: {hook['chars'][0].name} <-> {hook['chars'][1].name} "
             f"({hook['trait']})")
    else:
        who = ", ".join(c.name for c in hook.get("chars") or ()) or "county"
        _say(f"      * {hook['kind']}: {who}")
    _say(f"      * opening line: {hook['line']}")
    return hook


def cast_ids(realm):
    """The ids the hook names, [] for a plain county line."""
    hook = getattr(realm, "opening_hook", None)
    return [c["id"] for c in (hook or {}).get("cast", [])]


# --- the county blob ------------------------------------------------------------

def _start_date(start_date=None):
    d = start_date
    if d is None:
        try:
            from db.population_engine import START_DATE as d
        except Exception:
            d = datetime.date(1066, 1, 1)
    if isinstance(d, datetime.datetime):
        d = d.date()
    return d


def _node_is_coastal(node, map_nodes):
    """Best-effort check at map-node time whether a county touches coast/sea."""
    blob = node.get("blob") if isinstance(node.get("blob"), dict) else {}
    if blob.get("is_coastal") or blob.get("coastal") or blob.get("has_coast") or blob.get("is_port"):
        return True
    cid = node.get("id")
    if not cid:
        return False
    for n in map_nodes or ():
        nb = n.get("blob") if isinstance(n.get("blob"), dict) else {}
        if nb.get("county_id") == cid or n.get("parent_id") == cid:
            t = str(n.get("type") or "").lower()
            if t in ("coast", "beach", "sea", "harbour", "port"):
                return True
            if nb.get("is_coastal") or nb.get("coastal") or nb.get("is_port"):
                return True
    return False


def stamp_county(realm, map_nodes, start_date=None):
    """Write the hook into the lord's own county blob, in the map nodes the
    forge is about to insert. Returns the county id, or None."""
    hook = getattr(realm, "opening_hook", None)
    if not hook:
        return None
    cid = next((t.get("capital_id") for t in getattr(realm, "titles", []) or []
                if t.get("id") == "title_player" and t.get("capital_id")), None)
    node = next((n for n in map_nodes if n.get("id") == cid), None) if cid else None
    if node is None:
        print("[opening] the lord's county was not found: the plain line stands")
        return None
    blob = node.get("blob") if isinstance(node.get("blob"), dict) else {}
    # Verify coastal truth for wreck_or_cargo: a landlocked county switches
    # cleanly to the winter-cargo merchant variant before stamping the line.
    meta = dict(hook.get("meta") or {})
    if hook["kind"] == "wreck_or_cargo" and meta.get("variant") == "wreck":
        if not _node_is_coastal(node, map_nodes):
            meta["variant"] = "cargo"
            hook["meta"] = meta
            hook["line"] = describe("wreck_or_cargo", meta=meta)
            hook["title"] = _default_title("wreck_or_cargo", meta)
    plain = blob.get("issue_plain") if blob.get("issue_kind") in KINDS else blob.get("issue")
    blob["issue_plain"] = plain if isinstance(plain, str) and plain.strip() else None
    blob["issue"] = hook["line"]
    blob["issue_kind"] = hook["kind"]
    blob["issue_cast"] = [dict(c) for c in hook["cast"]]
    blob["issue_until"] = (_start_date(start_date)
                           + datetime.timedelta(days=HOOK_DAYS)).isoformat()
    blob["issue_title"] = hook.get("title") or _default_title(hook["kind"], meta)
    blob["issue_meta"] = meta
    blob["issue_deed_ids"] = list(hook.get("deed_ids") or [])
    blob["issue_matter_id"] = hook.get("matter_id") or ""
    blob["issue_facts"] = list(hook.get("facts") or [])
    # Crime-flow: a crime hook is HIDDEN at the forge (only the discoverer and
    # the doer know); the discoverer's walk-up sets the surfaced day. 0 = hidden;
    # an absent key (old worlds, synthetic blobs) reads as surfaced.
    if hook["kind"] in CRIME_KINDS:
        blob["issue_surfaced_day"] = 0
    else:
        blob.pop("issue_surfaced_day", None)
    if hook.get("trait"):
        blob["issue_trait"] = hook["trait"]
    else:
        blob.pop("issue_trait", None)
    node["blob"] = blob
    return cid


def read_blob(blob):
    """(kind, cast, trait) out of a county blob dict, or None for a plain line.
    Refuses anything malformed: a reader never trusts a half-written hook."""
    if not isinstance(blob, dict):
        return None
    kind = blob.get("issue_kind")
    cast = blob.get("issue_cast")
    if kind not in KINDS or not isinstance(cast, list):
        return None
    clean = [{"id": str(c["id"]), "role": str(c.get("role") or "")}
             for c in cast if isinstance(c, dict) and c.get("id")]
    meta = blob.get("issue_meta") if isinstance(blob.get("issue_meta"), dict) else {}
    if kind == "feud":
        if len(clean) != 2:
            return None
    elif kind == "exposed":
        is_crime = meta.get("variant") == "crime" or bool(meta.get("crime"))
        if is_crime:
            if len(clean) < 1:
                return None
        elif len(clean) != 2:
            return None
    elif kind in ("father_bastard", "steward_skim", "border_raid", "sanctuary"):
        if len(clean) < 1:
            return None
    # wreck_or_cargo and liege_or_charter may legitimately have 0 cast members; so may a
    # whodunnit as stamped (chamber_theft's finder is found at write_facts)
    return {"kind": kind, "cast": clean, "trait": blob.get("issue_trait") or None}


# --- the graph, after insert ----------------------------------------------------

def _q(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _edge(conn, table, a, b):
    return bool(_q(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                         "(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
                   {"a": a, "b": b}))


def _met(conn, x, y):
    return bool(_q(conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                         "RETURN a.id ORDER BY a.id LIMIT 1", {"a": x, "b": y}))


# --- the line, kept true (every reader asks here) --------------------------------

_BASE_SEATS = ("Chancellor", "Marshal", "Steward", "Spymaster", "Seneschal", "Advisor",
               "Chaplain", "Court Chaplain", "Physician", "Court Physician")


def seat_titles():
    titles = set(_BASE_SEATS)
    try:
        from db.religion_catalog import CATALOG
        titles |= {e["clergy"]["court"] for e in CATALOG.values()
                   if e.get("clergy", {}).get("court")}
    except Exception:
        pass
    return titles


def _bond(conn, table, a, b):
    return bool(_q(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]-(b:Character {{id: $b}}) "
                         "RETURN a.id ORDER BY a.id LIMIT 1", {"a": a, "b": b}))


def _game_day(conn):
    """GameState.current_date as a datetime.date, or None."""
    rows = _q(conn, "MATCH (g:GameState) RETURN g.current_date ORDER BY g.id LIMIT 1", {})
    day = rows[0][0] if rows else None
    if isinstance(day, datetime.datetime):
        day = day.date()
    return day if isinstance(day, datetime.date) else None


def _player_county_blob(conn):
    """(county_id, county_name, parsed_blob) for the player's capital county."""
    if conn is None:
        return "", "", None
    try:
        rows = _q(
            conn,
            "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
            "(l:LocationNode) WHERE 'Player' IN p.roles "
            "RETURN l.id, l.name, l.blob, t.id ORDER BY t.id, l.id LIMIT 1",
            {},
        )
        if not rows:
            rows = _q(
                conn,
                "MATCH (t:TitleNode {id: 'title_player'})-[:CAPITAL_LOCATION]->"
                "(l:LocationNode) RETURN l.id, l.name, l.blob, t.id ORDER BY l.id LIMIT 1",
                {},
            )
        if not rows:
            return "", "", None
        cid, cname, raw, _tid = rows[0]
        return str(cid or ""), str(cname or ""), _as_blob(raw)
    except Exception:
        return "", "", None


def _is_resolved(conn, kind):
    """True if this opening hook kind was explicitly resolved via a decision."""
    if conn is None or not kind:
        return False
    try:
        from db import matters
        ms = matters.load_matters_state(conn)
        res = ms.get("opening_resolved")
        return bool(isinstance(res, dict) and res.get(str(kind)))
    except Exception:
        return False


def mark_resolved(conn, kind, outcome="settled"):
    """Record an opening hook as resolved in GameState.matters_state so
    live_hook / live_issue / _adapt_opening_hook clear it immediately."""
    if conn is None or not kind:
        return False
    try:
        from db import matters
        ms = matters.load_matters_state(conn)
        box = dict(ms.get("opening_resolved") or {})
        box[str(kind)] = str(outcome or "settled")
        ms["opening_resolved"] = box
        matters.save_matters_state(conn, ms)
        matters.bump_epoch()
        return True
    except Exception as exc:
        print(f"[opening] mark_resolved skipped: {exc}")
        return False


def _deed_unabsolved(conn, deed_ids):
    if not deed_ids:
        return True
    try:
        rows = _q(conn, "MATCH (d:Deed) WHERE d.id IN $ids "
                        "RETURN coalesce(d.absolved, false), coalesce(d.punishment, '') "
                        "ORDER BY d.id", {"ids": list(deed_ids)})
        if not rows:
            return True
        return any((not r[0]) and not (r[1] or "") for r in rows)
    except Exception:
        return True


_CASE_STANDING = ("grievance", "inquiry", "accused", "bound_over", "tried")


def _crime_stands(conn, deed_ids):
    """A whodunnit's deed is still an open matter: not answered for, not let lie or kept quiet
    (matters_state 'witnessed', the brought crime's choice), and no case on it is settled."""
    if not deed_ids or not _deed_unabsolved(conn, deed_ids):
        return False
    try:
        from db import matters
        handled = matters.load_matters_state(conn).get("witnessed") or {}
        if any(d in handled for d in deed_ids):
            return False
    except Exception:
        pass
    try:
        rows = _q(conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $ids RETURN k.state ORDER BY k.id",
                  {"ids": list(deed_ids)})
        if any(str(r[0] or "") not in _CASE_STANDING for r in rows):
            return False
    except Exception:
        pass
    return True


def _still_true(conn, blob, hook):
    """Is the hook's line TRUE today? May raise: `live_hook` swallows it."""
    kind = hook["kind"]
    if _is_resolved(conn, kind):
        return False
    until = blob.get("issue_until")
    if until:
        try:
            end = datetime.date.fromisoformat(str(until)[:10])
        except ValueError:
            end = None
        today = _game_day(conn) if end is not None else None
        if end is not None and today is not None and today >= end:
            return False

    if kind in WHODUNNIT_KINDS:
        # crime-flow H: the crime stands until it is settled - answered for (a doom or an
        # absolution on the deed), let lie or kept quiet by the lord (matters' brought-crime
        # choice), or its case closed. Whoever found it or was wronged by it may die meanwhile.
        return _crime_stands(conn, list(blob.get("issue_deed_ids") or []))

    ids = [c["id"] for c in hook["cast"]]
    seated = []
    for cid in ids:
        rows = _q(conn, "MATCH (c:Character {id: $id}) "
                        "RETURN coalesce(c.is_dead, false), coalesce(c.council_of, ''), c.roles "
                        "ORDER BY c.id LIMIT 1", {"id": cid})
        if not rows or rows[0][0]:
            return False
        seated.append(rows[0])

    meta = blob.get("issue_meta") if isinstance(blob.get("issue_meta"), dict) else {}
    deed_ids = list(blob.get("issue_deed_ids") or [])

    if kind == "feud":
        rulers = {r[1] for r in seated}
        if len(rulers) != 1 or not next(iter(rulers)):
            return False
        lord = _q(conn, "MATCH (c:Character {id: $id}) RETURN c.roles ORDER BY c.id LIMIT 1",
                  {"id": next(iter(rulers))})
        if not lord or "Player" not in (lord[0][0] or []):
            return False
        seats = seat_titles()
        if not all(any(role in seats for role in (r[2] or [])) for r in seated):
            return False
        return _bond(conn, "IS_RIVAL", ids[0], ids[1])

    if kind == "exposed":
        if len(ids) >= 2 and meta.get("variant") != "crime":
            return _bond(conn, "IS_LOVER", ids[0], ids[1]) and _deed_unabsolved(conn, deed_ids)
        return _deed_unabsolved(conn, deed_ids)

    if kind == "father_bastard":
        rows = _q(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.birth_status, '') "
                        "ORDER BY c.id LIMIT 1", {"id": ids[0]})
        if rows and str(rows[0][0] or "").lower() == "legitimized":
            return False
        return True

    if kind == "steward_skim":
        # Steward must still hold seat or embezzlement audit/deed remains unresolved
        seats = seat_titles()
        still_steward = any(str(role).lower() == "steward" for role in (seated[0][2] or []))
        if not still_steward:
            return False
        try:
            from db import finance_engine as fe
            st = fe._load_state(conn)
            al = st.get("audit_last") or {}
            tid = str(meta.get("title_id") or "")
            rec = al.get(tid) if tid else next(iter(al.values()), None)
            if isinstance(rec, dict) and rec.get("heard") and not _deed_unabsolved(conn, deed_ids):
                return False
            # The treasury card (with the folded deed card's press choice) was settled AND
            # the charge was pressed: the case is in the courts' hands now. Without this the
            # fallback opening card came back beside the running case (Neon diff review 11-22).
            if isinstance(rec, dict) and rec.get("heard") and deed_ids and _q(
                    conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed) "
                          "WHERE d.id IN $ids AND coalesce(k.pressed, false) = true "
                          "RETURN d.id LIMIT 1", {"ids": list(deed_ids)}):
                return False
        except Exception:
            pass
        return True

    if kind == "border_raid":
        return True

    if kind == "wreck_or_cargo":
        variant = meta.get("variant") or "cargo"
        if variant == "wreck":
            wid = str(meta.get("wreck_id") or "")
            if wid:
                try:
                    from db import econ
                    est = econ.load(conn)
                    w = (est.get("wrecks") or {}).get(wid)
                    if not isinstance(w, dict) or str(w.get("status") or "open") != "open":
                        return False
                except Exception:
                    pass
            return True
        oid = str(meta.get("offer_id") or "")
        if oid:
            try:
                from db import finance_engine as fe
                st = fe._load_state(conn)
                o = (st.get("lifeline_offers") or {}).get(oid)
                if not isinstance(o, dict) or str(o.get("state") or "open") != "open":
                    return False
            except Exception:
                pass
        return True

    if kind == "sanctuary":
        rows = _q(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.sanctuary_since_day, 0) "
                        "ORDER BY c.id LIMIT 1", {"id": ids[0]})
        if rows and int(rows[0][0] or 0) <= 0:
            return False
        return True

    if kind == "liege_or_charter":
        variant = meta.get("variant") or "charter"
        if variant == "geld":
            try:
                from db import finance_engine as fe
                st = fe._load_state(conn)
                if not (st.get("geld") or {}).get("pending"):
                    return False
            except Exception:
                pass
            return True
        pid_pet = str(meta.get("petition_id") or "")
        if pid_pet:
            try:
                from db import petitions
                if petitions.petition_by_id(conn, pid_pet) is None:
                    return False
            except Exception:
                pass
        return True

    return True


def _as_blob(blob):
    try:
        if isinstance(blob, (str, bytes, bytearray)):
            blob = json.loads(blob) if blob else {}
    except (TypeError, ValueError):
        return None
    return blob if isinstance(blob, dict) else None


def _build_runtime_facts(conn, blob, hook):
    """Build 3-5 crisp grounded factual lines when blob lacks stored issue_facts."""
    stored = [str(x).strip() for x in (blob.get("issue_facts") or []) if str(x).strip()]
    if stored:
        return stored[:5]
    kind = hook["kind"]
    meta = blob.get("issue_meta") if isinstance(blob.get("issue_meta"), dict) else {}
    issue_line = str(blob.get("issue") or "").strip()
    names = []
    for c in hook["cast"]:
        cid = c.get("id")
        if cid and conn is not None:
            try:
                r = _q(conn, "MATCH (c:Character {id: $id}) RETURN c.name ORDER BY c.id LIMIT 1",
                       {"id": cid})
                names.append(str(r[0][0]) if r and r[0][0] else cid)
            except Exception:
                names.append(cid)
    out = []
    if issue_line:
        out.append(f"Active Day-1 matter before the council: {issue_line}.")
    if kind == "feud" and len(names) >= 2:
        out.append(f"{names[0]} and {names[1]} are open rivals at the council table.")
        out.append("Their quarrel has been witnessed by the whole board and awaits the lord's ruling.")
    elif kind == "exposed":
        ph = trait_phrase(hook.get("trait"))
        if len(names) >= 2:
            out.append(f"The {ph} between {names[0]} and {names[1]} is known to the lord and the seated council.")
        elif names:
            out.append(f"Accusations against {names[0]} are known to the lord and the seated council.")
        out.append("The table must decide whether to press the matter in court or hush it.")
    elif kind == "father_bastard" and names:
        hush = _fmt_lsd(int(meta.get("hush_pence") or 240))
        out.append(f"{names[0]} has surfaced as an unacknowledged bastard of the late house head.")
        out.append(f"Options before the board: hush the claim ({hush}), acknowledge and legitimise, or deny and cast out.")
    elif kind == "steward_skim" and names:
        amt = _fmt_lsd(int(meta.get("pence") or 360))
        out.append(f"An audit of the chest found {amt} missing under {names[0]}'s stewardship.")
        out.append("The council can dismiss the steward and press the embezzlement charge.")
    elif kind == "border_raid":
        who = names[0] if names else (meta.get("raider_name") or "neighbouring riders")
        out.append(f"Riders from {who}'s marches raided the outlying hamlets days before the council sat.")
        out.append("Banditry and unrest have spiked; patrols, retinue strength, and timber relief are on the table.")
    elif kind == "wreck_or_cargo":
        if meta.get("variant") == "wreck":
            out.append("A foreign cog broke up on the county coast two days ago, leaving wine, cloth, and grain ashore.")
            out.append("The council must weigh claiming the cargo for the chest against restoring it to its merchants.")
        else:
            unit_d = int(meta.get("unit_d") or _cargo_unit_d(str(meta.get("good") or "grain_sack")))
            units = int(meta.get("units") or 16)
            out.append(f"An outland merchant captain offers {units} sacks of winter grain at {_fmt_lsd(unit_d)} each.")
            out.append("The offer stands only while the merchant remains in port.")
    elif kind == "sanctuary" and names:
        out.append(f"{names[0]} fled into church sanctuary four days ago after a fatal quarrel.")
        out.append("The hue halts while they stay; after forty days they abjure the realm unless pardoned.")
    elif kind == "liege_or_charter":
        if meta.get("variant") == "geld":
            amt = _fmt_lsd(int(meta.get("geld_pence") or 420))
            out.append(f"A royal geld writ demands {amt} from the county chest before the month closes.")
        else:
            out.append("Leading townsmen have brought a charter petition backed by burgess silver.")
    return out[:5]


def live_hook(conn, blob=None):
    """The county blob's live opening hook dict, or None when expired/resolved/plain.

    Backwards-compatible with `live_hook(conn, blob)` AND callable as
    `live_hook(conn)` (auto-resolving the player's capital county blob).
    Returns:
        {
            "kind": str,
            "cast": [{"id": str, "role": str}, ...],
            "trait": str | None,
            "title": str,
            "issue": str,
            "issue_plain": str | None,
            "deed_ids": list[str],
            "matter_id": str | None,
            "facts": list[str],
            "meta": dict,
        }
    """
    if blob is None:
        _cid, _cname, blob = _player_county_blob(conn)
    else:
        blob = _as_blob(blob)
    hook = read_blob(blob)
    if hook is None:
        return None
    if not is_surfaced(blob):
        return None
    try:
        if conn is not None and not _still_true(conn, blob, hook):
            return None
    except Exception:
        pass
    meta = dict(blob.get("issue_meta") or {}) if isinstance(blob.get("issue_meta"), dict) else {}
    deed_ids = [str(d) for d in (blob.get("issue_deed_ids") or []) if d]
    matter_id = str(blob.get("issue_matter_id") or "").strip() or f"opening:{hook['kind']}"
    facts = _build_runtime_facts(conn, blob, hook)
    return {
        "kind": hook["kind"],
        "cast": hook["cast"],
        "trait": hook["trait"],
        "title": str(blob.get("issue_title") or _default_title(hook["kind"], meta)),
        "issue": str(blob.get("issue") or ""),
        "issue_plain": blob.get("issue_plain"),
        "deed_ids": deed_ids,
        "matter_id": matter_id,
        "facts": facts,
        "meta": meta,
    }


def is_surfaced(blob):
    """False only while a hidden crime hook waits for its discoverer's walk-up
    (`issue_surfaced_day` present and 0). Absent = surfaced (old worlds)."""
    if not isinstance(blob, dict) or "issue_surfaced_day" not in blob:
        return True
    try:
        return int(blob.get("issue_surfaced_day") or 0) > 0
    except (TypeError, ValueError):
        return True


def mark_surfaced(conn, day_ord):
    """The discoverer has told the lord: every live_hook reader wakes at once.
    Idempotent; a no-op when the hook is already surfaced or absent."""
    try:
        cid, _cname, blob = _player_county_blob(conn)
    except Exception:
        return False
    if not cid or not isinstance(blob, dict) or is_surfaced(blob):
        return False
    _update_county_blob(conn, cid, {"issue_surfaced_day": int(day_ord)})
    print(f"[opening] the hook surfaced on day {int(day_ord)}")
    return True


def live_issue(conn, blob=None):
    """THE county line every reader tells (the first council, the chronicle,
    every NPC's county talk): the hook's line while `live_hook` holds, else the
    county's own everyday line (`issue_plain`, '' when there was none)."""
    line = ""
    try:
        if blob is None:
            _cid, _cname, blob = _player_county_blob(conn)
        else:
            blob = _as_blob(blob)
        if blob is None:
            return ""
        raw = blob.get("issue")
        line = "" if raw is None else str(raw)
        if read_blob(blob) is None or live_hook(conn, blob) is not None:
            return line
        plain = blob.get("issue_plain")
        return "" if plain is None else str(plain)
    except Exception:
        return line


def hook_prompt_facts(conn, blob=None):
    """3-5 crisp grounded factual lines naming exact dates, people, deeds, and
    sums for THE COUNCIL and ACTIVE COUNCIL MATTER & VERIFIED FACTS."""
    h = live_hook(conn, blob)
    if not h:
        # crime-flow W1: while no hook is known, the coming matter is the
        # steward's Day-1 works proposal (db/opening_works.py) - its data lines
        try:
            b = _player_county_blob(conn)[2] if blob is None else _as_blob(blob)
            if isinstance(b, dict) and isinstance(b.get("opening_works"), dict):
                from db import opening_works
                return opening_works.facts(conn)[:5]
        except Exception:
            pass
        return []
    return list(h.get("facts") or [])[:5]


def hook_matter_id(conn, blob=None):
    """The linked native or opening-hook matter ID so Day-1 council auto-leads
    with the opening drama, or None if no live hook stands."""
    h = live_hook(conn, blob)
    if not h:
        return None
    return h.get("matter_id") or f"opening:{h['kind']}"


# --- post-insert fact seeding ---------------------------------------------------

def _meet_lord(conn, player_id, who, notes):
    if _met(conn, player_id, who.id):
        return
    ph = _q(conn, "MATCH (c:Character {id: $id}) "
                  "RETURN coalesce(c.is_placeholder, false) ORDER BY c.id LIMIT 1",
            {"id": who.id})
    if not ph or ph[0][0]:
        notes.append(f"{who.name} is a placeholder: the lord is not marked as having met them")
        return
    from db.acquaintance import ensure_has_met
    ensure_has_met(conn, player_id, who.id)
    notes.append(f"the lord is marked as having met {who.name}")


def _on_council(conn, player_id, cid):
    try:
        return bool(_q(conn, "MATCH (c:Character {id: $id}) WHERE c.council_of = $p "
                             "RETURN c.id ORDER BY c.id LIMIT 1",
                       {"id": cid, "p": player_id}))
    except Exception:
        return False


def _seated_council_ids(conn, player_id):
    """Every living seated councillor of `player_id`, deterministic order."""
    seats = seat_titles()
    out = []
    try:
        rows = _q(conn, "MATCH (c:Character) WHERE c.council_of = $p "
                        "AND coalesce(c.is_dead, false) = false "
                        "RETURN c.id, c.roles ORDER BY c.id", {"p": player_id})
        for cid, roles in rows:
            if cid and cid != player_id and any(r in seats for r in (roles or [])):
                out.append(cid)
    except Exception:
        pass
    return out


def _player_context(conn, realm, player_id):
    """Resolve (title_id, county_id, county_name, fort_id) for the player."""
    title_id, county_id, county_name, fort_id = "", "", "", ""
    try:
        rows = _q(
            conn,
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"p": player_id},
        )
        tier_rank = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
        if rows:
            rows.sort(key=lambda r: (-tier_rank.get(str(r[1] or ""), 0), str(r[0] or "")))
            title_id = str(rows[0][0] or "")
        # The seat's COUNT title, the one the docket reads (council_session.
        # fiscal_title): a Duke/King start must not land the hook, its deed and
        # its blob writes on the duchy (crime-flow A2 item 1).
        try:
            from db import council_session as _cs
            seat_tid = _cs.seat_count_title(conn, player_id)
        except Exception:
            seat_tid = None
        if seat_tid:
            title_id = str(seat_tid)
        for tid_try in ([title_id, "title_player"] if title_id else ["title_player"]):
            if not tid_try:
                continue
            cr = _q(
                conn,
                "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "RETURN l.id, l.name ORDER BY l.id LIMIT 1",
                {"t": tid_try},
            )
            if cr:
                county_id, county_name = str(cr[0][0] or ""), str(cr[0][1] or "")
                if not title_id:
                    title_id = tid_try
                break
        if not county_id:
            cap = next((t.get("capital_id") for t in getattr(realm, "titles", []) or []
                        if t.get("id") == "title_player" and t.get("capital_id")), "")
            if cap:
                county_id = str(cap)
                nr = _q(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1",
                        {"id": county_id})
                county_name = str(nr[0][0]) if nr and nr[0][0] else ""
        if county_id:
            fr = _q(
                conn,
                "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) "
                "RETURN f.id ORDER BY f.id LIMIT 1",
                {"c": county_id},
            )
            if fr and fr[0][0]:
                fort_id = str(fr[0][0])
        if not fort_id and title_id:
            # Every hook's deed is stamped with this fort (deeds.press reads it
            # to open the case at the lord's own court): never leave it "".
            from db import finance_engine as _fe
            fort_id = str(_fe._seat_fort(conn, title_id) or "")
    except Exception:
        pass
    return title_id, county_id, county_name or "the county", fort_id


def _teach_table(conn, deed_id, player_id, council_ids, learn_min, notes, extra_ids=()):
    """Grant KNOWS_DEED (via 'told', believed, quiet backfill) to the lord,
    every seated councillor, and any extra named parties so the whole council
    and justice/deed adapters share one truth on Day 1."""
    if not deed_id:
        return
    from db import deeds as _deeds
    sctx = {"backfill": True}
    targets = []
    for cid in [player_id, *council_ids, *extra_ids]:
        if cid and cid not in targets:
            targets.append(cid)
    taught = 0
    for cid in targets:
        try:
            if _deeds.learn(conn, cid, deed_id, "told", minute=learn_min,
                            feel=False, queue=False, sctx=sctx, belief="believed"):
                taught += 1
        except Exception as exc:
            notes.append(f"KNOWS_DEED {deed_id} for {cid[:8]} skipped: {exc}")
    notes.append(f"KNOWS_DEED {deed_id} taught to lord + {len(council_ids)} councillors ({taught} new)")


def _update_county_blob(conn, county_id, updates):
    """Merge `updates` into the county LocationNode.blob safely."""
    if not county_id:
        return
    try:
        rows = _q(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob ORDER BY l.id LIMIT 1",
                  {"id": county_id})
        blob = _as_blob(rows[0][0]) if rows else None
        if blob is None:
            blob = {}
        blob.update(updates)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                     {"id": county_id, "b": json.dumps(blob)})
    except Exception as exc:
        _say(f"    * [opening] county blob update skipped: {exc}")


def _clear_hook(conn, county_id, notes):
    """Crime-flow H: no whodunnit could be made true (no chest, no keep, no household): the hook is
    taken off the county - read_blob refuses an empty kind, so every reader tells the county's own
    everyday line again - rather than left dark with nothing behind it."""
    if not county_id:
        return
    try:
        rows = _q(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob ORDER BY l.id LIMIT 1",
                  {"id": county_id})
        blob = (_as_blob(rows[0][0]) if rows else None) or {}
        _update_county_blob(conn, county_id, {
            "issue": blob.get("issue_plain"), "issue_kind": "", "issue_cast": [],
            "issue_facts": [], "issue_deed_ids": [], "issue_matter_id": "", "issue_meta": {}})
        notes.append("no opening crime could be made true: the county keeps its own line")
    except Exception as exc:
        notes.append(f"opening hook clear skipped: {exc}")


def write_facts(conn, realm, player_id):
    """AFTER the big COMMIT. Makes every assertion of the rolled opening hook
    TRUE in the graph, mints fresh 2-10d native state + Deeds, and grants
    KNOWS_DEED to the lord AND every seated councillor.

    Returns {"cast": [ids_met_in_hall], "notes": [str]}; never raises."""
    hook = getattr(realm, "opening_hook", None)
    out = {"cast": [], "notes": []}
    if not hook or not player_id or conn is None:
        return out
    chars = list(hook.get("chars") or ())
    hall = hall_ids(realm, player_id)
    hers = [w for w in chars if w.id in hall or _on_council(conn, player_id, w.id)]
    # A bastard or sanctuary fugitive is brought into the lord's awareness so
    # portraits and dossiers resolve cleanly when they belong to the hall.
    if hook["kind"] == "father_bastard" and chars and chars[0] not in hers:
        hers.append(chars[0])
    out["cast"] = [w.id for w in hers]
    notes = out["notes"]

    start_d = _game_day(conn) or _start_date()
    start_ord = start_d.toordinal()
    start_min = start_ord * 1440 + 8 * 60
    title_id, county_id, county_name, fort_id = _player_context(conn, realm, player_id)
    council_ids = _seated_council_ids(conn, player_id)
    meta = dict(hook.get("meta") or {})
    meta["title_id"] = title_id
    meta["county_id"] = county_id
    meta["county_name"] = county_name
    if hook["kind"] in ("wreck_or_cargo", "liege_or_charter") and not (county_id and county_name):
        # Their place is the lord's county, resolved only now (they were dealt before the
        # map existed): with no county found nothing is written - no fact names a blank.
        notes.append(f"{hook['kind']}: the lord's county was not found, nothing written")
        print(f"[opening] {hook['kind']}: the lord's county was not found: no facts written")
        return out
    deed_ids = []
    facts = []
    matter_id = f"opening:{hook['kind']}"
    line_override = None
    title_override = None
    kind_override = None        # crime-flow H: a whodunnit whose pieces were missing became another
    cast_override = None        # ... and its cast is the graph's finder / wronged (never the doer)
    cleared = False             # ... or none could be made: the hook is taken off the county
    pend = None                 # crime-flow FR1: an opening crime is dealt here, made on Day 2

    try:
        from db import deeds as _deeds
        from db import familiarity as _fam
        _deeds.configure(conn)

        for who in chars:
            if who.id in out["cast"]:
                _meet_lord(conn, player_id, who, notes)
            else:
                notes.append(f"{who.name} is no soul of the lord's hall: named to him, "
                             "not marked as met")
            if _fam.ensure_fact(conn, player_id, who.id, "name", via=VIA):
                notes.append(f"the lord now knows {who.name}'s name")

        kind = hook["kind"]

        # ------------------------------------------------------------------ 1. feud
        if kind == "feud" and len(chars) >= 2:
            a, b = chars[0], chars[1]
            for x, y in ((a.id, b.id), (b.id, a.id)):
                if not _edge(conn, "IS_RIVAL", x, y):
                    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                                 "CREATE (a)-[:IS_RIVAL]->(b)", {"a": x, "b": y})
                    notes.append(f"IS_RIVAL {x[:8]}->{y[:8]} written by opening hook")
                row = _q(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                               "(b:Character {id: $b}) RETURN r.score "
                               "ORDER BY r.score LIMIT 1", {"a": x, "b": y})
                if row and int(row[0][0] or 0) > ORGANIC_LINE:
                    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                                 "(b:Character {id: $b}) SET r.score = $s",
                                 {"a": x, "b": y, "s": ORGANIC_LINE - 5})
                    notes.append(f"OPINION_OF {x[:8]}->{y[:8]} set to {ORGANIC_LINE - 5}")
            deed_day = start_ord - 4
            deed_min = start_min - 4 * 1440
            sa = meta.get("a_seat") or (hook.get("seats") or (None, None))[0] or "officer"
            sb = meta.get("b_seat") or (hook.get("seats") or (None, None))[1] or "officer"
            did = _deeds.record(
                conn, "slight", a.id, victim_id=b.id,
                fort_id=fort_id, county_id=county_id, minute=deed_min,
                origin="opening", crime_key="",
                text=f"In open hall on {_date_words(deed_day)}, {a.name} ({sa}) publicly slighted {b.name} ({sb}) over precedence and authority",
                deed_id=f"deed_opening_feud_{a.id}_{b.id}",
                teach_doers=True,
            )
            if did:
                deed_ids.append(did)
                _teach_table(conn, did, player_id, council_ids, start_min - 2 * 1440,
                             notes, extra_ids=(a.id, b.id))
            facts = [
                f"On {_date_words(deed_day)}, {a.name} ({sa}) publicly slighted {b.name} ({sb}) in the hall.",
                f"{a.name} and {b.name} now sit at the council table as open rivals, dividing the board.",
                f"The lord and all {len(council_ids)} seated councillors know of the quarrel.",
                f"Motions before the table: command them to reconcile, dismiss {a.name}, or dismiss {b.name}.",
            ]
            matter_id = "opening:feud"
            notes.append(f"feud verified: IS_RIVAL both ways between {a.name} and {b.name}")

        # --------------------------------------------------------------- 2. exposed
        elif kind == "exposed":
            deed_day = start_ord - 3
            deed_min = start_min - 3 * 1440
            if len(chars) >= 2 and meta.get("variant") != "crime":
                a, b = chars[0], chars[1]
                for x, y in ((a.id, b.id), (b.id, a.id)):
                    if not _edge(conn, "IS_LOVER", x, y):
                        notes.append(f"NO IS_LOVER {x[:8]}->{y[:8]}: the affair is not in the graph")
                for who in (a, b):
                    made = _fam.ensure_fact(conn, player_id, who.id, "secret", via=VIA,
                                            claim=hook["line"])
                    held = "secret" in _fam.learned_facts(conn, player_id, who.id)
                    try:
                        s_did = _deeds.secret_deed_for(conn, who.id, hook["line"])
                        if s_did:
                            _teach_table(conn, s_did, player_id, council_ids,
                                         start_min - 2 * 1440, notes)
                    except Exception as exc:
                        notes.append(f"secret deed not learned for {who.name}: {exc}")
                    if made:
                        notes.append(f"KNOWS_FACT secret written: lord -> {who.name}")
                    elif not held:
                        notes.append(f"{who.name} holds no secret text: no fact written")
                # Mint a fresh 3-day-old intimacy deed dated inside DEED_NEWS_DAYS
                # so the court, dossiers, and council all see the recent exposure.
                trait = hook.get("trait") or meta.get("trait") or ""
                d_facts = []
                if trait == "Adulterer":
                    d_facts.append("married_other")
                elif trait == "Incestuous":
                    d_facts.append("kin")
                did = _deeds.record(
                    conn, "intimacy", a.id, partner_ids=[b.id],
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    facts=d_facts, ref_id=trait, origin="opening",
                    text=f"On {_date_words(deed_day)}, the {trait_phrase(trait)} between {a.name} and {b.name} was exposed before the hall",
                    deed_id=f"deed_opening_exposed_{a.id}_{b.id}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440,
                                 notes, extra_ids=(a.id, b.id))
                    drow = _deeds.get(conn, did) or {}
                    if drow.get("crime_key"):
                        matter_id = f"deed:{did}"
                    else:
                        matter_id = "opening:exposed"
                    meta["deed_id"] = did
                    meta["crime_key"] = drow.get("crime_key") or ""
                facts = [
                    f"On {_date_words(deed_day)}, the {trait_phrase(trait)} between {a.name} and {b.name} became known to the hall.",
                    f"Both the lord and all {len(council_ids)} seated councillors know the facts of the exposure.",
                    "The council must weigh pressing the charge in court against hushing the scandal.",
                ]
            elif chars:
                a = chars[0]
                ck = str(meta.get("crime") or "theft")
                phrase = str(meta.get("phrase") or "wrongdoing in the hall")
                _fam.ensure_fact(conn, player_id, a.id, "secret", via=VIA, claim=hook["line"])
                did = _deeds.record(
                    conn, ck, a.id, victim_id=player_id,
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    origin="opening",
                    text=f"On {_date_words(deed_day)}, {a.name} was caught {phrase}",
                    deed_id=f"deed_opening_exposed_{a.id}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440,
                                 notes, extra_ids=(a.id,))
                    matter_id = f"deed:{did}"
                    meta["deed_id"] = did
                facts = [
                    f"On {_date_words(deed_day)}, {a.name} was exposed for {phrase}.",
                    f"Both the lord and all {len(council_ids)} seated councillors know of the deed.",
                    "The council must weigh pressing the charge in court against hushing the scandal.",
                ]

        # --------------------------------------------------------- 3. father_bastard
        elif kind == "father_bastard" and chars:
            child = chars[0]
            deed_day = start_ord - 4
            deed_min = start_min - 4 * 1440
            father_id = str(meta.get("father_id") or "")
            father_name = str(meta.get("father_name") or "")
            if not father_id:
                frow = _q(
                    conn,
                    "MATCH (f:Character)-[:IS_PARENT_OF]->(p:Character {id: $p}) "
                    "WHERE f.gender = 'Male' RETURN f.id, f.name ORDER BY f.id LIMIT 1",
                    {"p": player_id},
                )
                if frow:
                    father_id, father_name = str(frow[0][0] or ""), str(frow[0][1] or "")
                    meta["father_id"], meta["father_name"] = father_id, father_name
            try:
                conn.execute("MATCH (c:Character {id: $c}) SET c.birth_status = 'bastard'",
                             {"c": child.id})
            except Exception as exc:
                notes.append(f"birth_status update skipped: {exc}")
            try:
                from db import paternity
                paternity.ensure_schema(conn)
            except Exception as exc:
                notes.append(f"paternity schema skipped: {exc}")
            if father_id:
                did = _deeds.record(
                    conn, "intimacy", father_id, subject_ids=[child.id],
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    facts=["unwed"], ref_id="Secret Child", origin="opening",
                    crime_key="",
                    text=f"On {_date_words(deed_day)}, word surfaced that {child.name} is the late {father_name}'s unacknowledged bastard",
                    deed_id=f"deed_opening_bastard_{child.id}",
                    teach_doers=False,
                )
                try:
                    if not _edge(conn, "SIRED", father_id, child.id):
                        conn.execute(
                            "MATCH (f:Character {id: $f}), (c:Character {id: $c}) "
                            "CREATE (f)-[:SIRED {deed_id: $d}]->(c)",
                            {"f": father_id, "c": child.id, "d": str(did or "")},
                        )
                        notes.append(f"SIRED edge created: {father_id[:8]} -> {child.id[:8]}")
                except Exception as exc:
                    notes.append(f"SIRED edge skipped: {exc}")
            else:
                did = _deeds.record(
                    conn, "concealment", child.id, subject_ids=[child.id],
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    ref_id="Secret Child", origin="opening", crime_key="",
                    text=f"On {_date_words(deed_day)}, {child.name} surfaced as an unacknowledged bastard of the late house head",
                    deed_id=f"deed_opening_bastard_{child.id}",
                    teach_doers=False,
                )
            if did:
                deed_ids.append(did)
                meta["deed_id"] = did
                _teach_table(conn, did, player_id, council_ids, start_min - 2 * 1440,
                             notes, extra_ids=(child.id,))
            hush_s = _fmt_lsd(int(meta.get("hush_pence") or 240))
            parent_bit = f"the late {father_name}" if father_name else "the late house head"
            facts = [
                f"On {_date_words(deed_day)}, {child.name} surfaced with a claim to be {parent_bit}'s unacknowledged bastard.",
                f"{child.name} is currently recorded as an unacknowledged bastard; the lord and council all know of the claim.",
                f"Three courses stand before the council: hide and hush the claim ({hush_s}), acknowledge and legitimise {child.name}, or deny and cast them out.",
            ]
            matter_id = "opening:father_bastard"

        # ------------------------------------- 4 + 9-11. the opening crimes (DEALT only)
        elif kind in CRIME_KINDS:
            # crime-flow FR1: a forged keep has no rooms until the lord first walks into it, so
            # no chest, chamber or strongbox can be found here. The forge only DEALS the kind
            # (stamp_county hid it, issue_surfaced_day 0); make_pending MAKES it at the dawn of
            # Day 2 (dated the night of Day 1-2), the finder learns it that afternoon and the
            # word comes on Day 3 at 09:00. Nothing is written here that anyone could know.
            pend = {"day": start_ord + 1, "start_ord": start_ord,
                    "deed_id": _predicted_deed(kind, player_id, meta)}
            matter_id = f"opening:{kind}"
        # ------------------------------------------------------------ 5. border_raid
        elif kind == "border_raid" and chars:
            raider = chars[0]
            deed_day = start_ord - 3
            deed_min = start_min - 3 * 1440
            did = _deeds.record(
                conn, "ravage_lands", raider.id, victim_id=player_id,
                fort_id=fort_id, county_id=county_id, minute=deed_min,
                origin="opening", crime_key="",
                text=f"On {_date_words(deed_day)}, riders out of {raider.name}'s marches raided the outlying hamlets of {county_name}",
                deed_id=f"deed_opening_raid_{county_id or raider.id}",
                teach_doers=True,
            )
            if did:
                deed_ids.append(did)
                meta["deed_id"] = did
                _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440,
                             notes)
            burnt_total = 0
            burnt_places = []
            try:
                from db import raid_burn
                rb = raid_burn.burn_for_raid(
                    conn, {"id": f"opening_raid_{county_id}"},
                    riders=18, defenders=8, county=county_id,
                    day_ord=deed_day, by=raider.name,
                )
                if isinstance(rb, dict) and int(rb.get("burnt") or 0) > 0:
                    burnt_total = int(rb["burnt"])
                    burnt_places = list(rb.get("places") or [])
                    meta["houses_burnt"] = burnt_total
                    meta["burnt_places"] = burnt_places
                    notes.append(f"raid_burn burned {burnt_total} house(s) in {county_name}")
            except Exception as exc:
                notes.append(f"raid_burn aftermath skipped: {exc}")
            # Bump county banditry and unrest so patrol_road / unrest matters wake natively
            try:
                rows = _q(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob ORDER BY l.id LIMIT 1",
                          {"id": county_id})
                cb = _as_blob(rows[0][0]) if rows else {}
                if cb is not None and county_id:
                    cb["banditry"] = max(45, int(cb.get("banditry") or 0) + 20)
                    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                                 {"id": county_id, "b": json.dumps(cb)})
            except Exception as exc:
                notes.append(f"county banditry bump skipped: {exc}")
            try:
                from db import finance_engine as fe
                fstate = fe._load_state(conn)
                if title_id:
                    unr = fstate.setdefault("unrest", {})
                    unr[title_id] = min(90, int(unr.get(title_id, 0) or 0) + 12)
                    fe._save_state(conn, fstate)
            except Exception as exc:
                notes.append(f"county unrest bump skipped: {exc}")
            place_bit = ""
            if burnt_places:
                pnames = ", ".join(p.get("name") or "an outlying hamlet" for p in burnt_places[:2])
                place_bit = f" ({burnt_total} cottages burned at {pnames})"
            facts = [
                f"On {_date_words(deed_day)}, riders from {raider.name}'s marches raided {county_name}{place_bit}.",
                "Outlying roads are unsafe, banditry has surged past 45, and village unrest is rising.",
                f"The lord and all {len(council_ids)} seated councillors have received word of the raid.",
                "Options before the board: put sworn men on road patrol, raise the retinue, or grant timber for rebuilding.",
            ]
            matter_id = f"fiscal:{title_id}:banditry:{county_id}" if (title_id and county_id) else "opening:border_raid"

        # --------------------------------------------------------- 6. wreck_or_cargo
        elif kind == "wreck_or_cargo":
            deed_day = start_ord - 2
            deed_min = start_min - 2 * 1440
            variant = meta.get("variant") or "cargo"
            if variant == "wreck":
                # Confirm coast against live sea_lanes too
                is_coast = False
                try:
                    from db import sea_lanes
                    pot = sea_lanes.potential_ports(conn) or {}
                    ports = sea_lanes.ports(conn) or {}
                    is_coast = any(
                        isinstance(v, dict) and (v.get("county") == county_id or v.get("county_id") == county_id)
                        for v in (*pot.values(), *ports.values())
                    ) or county_id in pot or county_id in ports
                except Exception:
                    is_coast = False
                if not is_coast:
                    variant = "cargo"
                    meta["variant"] = "cargo"
                    line_override = describe("wreck_or_cargo", meta=meta)
                    title_override = _default_title("wreck_or_cargo", meta)
            if variant == "wreck":
                wid = f"wreck_opening_{county_id or 'coast'}"
                try:
                    from db import econ
                    est = econ.load(conn)
                    est.setdefault("wrecks", {})[wid] = {
                        "county": county_id,
                        "goods": {"wine_cask": 6.0, "cloth_bolt": 8.0, "grain_sack": 10.0},
                        "day": deed_day,
                        "owner_title": "",
                        "bound_for": "",
                        "status": "open",
                    }
                    econ.save(conn, est)
                    meta["wreck_id"] = wid
                    notes.append(f"econ_state.wrecks[{wid}] seeded for {county_name}")
                except Exception as exc:
                    notes.append(f"wreck seed skipped: {exc}")
                did = _deeds.record(
                    conn, "calamity", player_id,
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    origin="opening", crime_key="",
                    text=f"On {_date_words(deed_day)}, a foreign cog broke up on the coast of {county_name}, washing wine, cloth, and grain ashore",
                    deed_id=f"deed_opening_wreck_{county_id or 'coast'}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    meta["deed_id"] = did
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440, notes)
                facts = [
                    f"On {_date_words(deed_day)}, a foreign cog wrecked on the coast of {county_name}.",
                    "Six casks of wine, eight bolts of cloth, and ten sacks of grain sit salvaged on the shore.",
                    "The council must decide whether to claim the wreck for the hall or restore it to its merchants.",
                ]
                matter_id = f"fiscal:{title_id}:wreck:{wid}" if title_id else "opening:wreck_or_cargo"
            else:
                units = int(meta.get("units") or 16)
                unit_d = _cargo_unit_d("grain_sack")
                meta["unit_d"] = unit_d
                total_s = _fmt_lsd(units * unit_d)
                oid = f"lifeline|opening_{county_id or 'port'}|grain_sack"
                try:
                    from db import finance_engine as fe
                    fstate = fe._load_state(conn)
                    fstate.setdefault("lifeline_offers", {})[oid] = {
                        "id": oid,
                        "trip_id": f"opening_{county_id or 'port'}",
                        "good": "grain_sack",
                        "units": float(units),
                        "unit_d": int(unit_d),
                        "title_id": title_id,
                        "county_id": county_id,
                        "county_name": county_name,
                        "port_sid": "",
                        "raised_day": deed_day,
                        "expires_day": start_ord + 14,
                        "state": "open",
                    }
                    fe._save_state(conn, fstate)
                    meta["offer_id"] = oid
                    notes.append(f"finance_state.lifeline_offers[{oid}] seeded ({units} grain @ {unit_d}d)")
                except Exception as exc:
                    notes.append(f"lifeline offer seed skipped: {exc}")
                did = _deeds.record(
                    conn, "fair", player_id,
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    origin="opening", crime_key="",
                    text=f"On {_date_words(deed_day)}, an outland merchant captain arrived at {county_name} offering {units} sacks of winter grain for {total_s}",
                    deed_id=f"deed_opening_cargo_{county_id or 'port'}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    meta["deed_id"] = did
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440, notes)
                facts = [
                    f"On {_date_words(deed_day)}, an outland merchant captain reached {county_name} with {units} sacks of winter grain.",
                    f"The merchant asks {_fmt_lsd(unit_d)} per sack ({total_s} in full) and will sail on in two weeks.",
                    "The council must decide whether to spend silver from the chest for winter stores or turn the captain away.",
                ]
                matter_id = "opening:wreck_or_cargo"

        # -------------------------------------------------------------- 7. sanctuary
        elif kind == "sanctuary" and chars:
            fug = chars[0]
            deed_day = start_ord - 4
            deed_min = start_min - 4 * 1440
            # Locate a church or chapel in the player's county / seat fort
            church_id, church_name = "", "the parish church"
            church_queries = []
            if county_id:
                church_queries.append((
                    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode)"
                    "-[:CONTAINS]->(b:LocationNode) "
                    "WHERE b.name CONTAINS 'Church' OR b.name CONTAINS 'Chapel' "
                    "RETURN b.id, b.name ORDER BY b.id LIMIT 1",
                    {"c": county_id},
                ))
                church_queries.append((
                    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(b:LocationNode) "
                    "WHERE b.name CONTAINS 'Church' OR b.name CONTAINS 'Chapel' "
                    "RETURN b.id, b.name ORDER BY b.id LIMIT 1",
                    {"c": county_id},
                ))
            if fort_id:
                church_queries.append((
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) "
                    "WHERE r.name CONTAINS 'Chapel' OR r.name CONTAINS 'Shrine' "
                    "RETURN r.id, r.name ORDER BY r.id LIMIT 1",
                    {"f": fort_id},
                ))
            for q_ch, q_params in church_queries:
                try:
                    crow = _q(conn, q_ch, q_params)
                    if crow and crow[0][0]:
                        church_id, church_name = str(crow[0][0]), str(crow[0][1] or church_name)
                        break
                except Exception:
                    continue
            if church_id:
                try:
                    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
                                 {"c": fug.id})
                    conn.execute(
                        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                        "CREATE (c)-[:LOCATED_IN]->(l)",
                        {"c": fug.id, "l": church_id},
                    )
                    notes.append(f"{fug.name} placed in {church_name} for sanctuary")
                except Exception as exc:
                    notes.append(f"sanctuary move skipped: {exc}")
            try:
                conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d",
                             {"c": fug.id, "d": int(deed_day)})
            except Exception:
                try:
                    from db import schema
                    schema.ensure_migrations(conn)
                    conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d",
                                 {"c": fug.id, "d": int(deed_day)})
                except Exception as exc:
                    notes.append(f"sanctuary_since_day write skipped: {exc}")
            did = _deeds.record(
                conn, "murder", fug.id,
                place_id=church_id or fort_id, fort_id=fort_id, county_id=county_id,
                minute=deed_min, origin="opening", crime_key="murder",
                text=f"On {_date_words(deed_day)}, {fug.name} killed a man in a quarrel and fled into {church_name} for sanctuary",
                deed_id=f"deed_opening_sanctuary_{fug.id}",
                teach_doers=True,
            )
            case_id = ""
            try:
                from db import justice_engine as je
                case_id = je.mint_case(
                    conn, f"opening_sanctuary_{fug.id}", "murder", fug.id,
                    accuser_id="", victim_id="", fort_id=fort_id, county_id=county_id,
                    minted_minute=deed_min,
                    detail={"lord_told": True, "opening_hook": True},
                    state="grievance", deed_id=str(did or ""),
                ) or ""
                if case_id:
                    notes.append(f"sanctuary case minted: {case_id}")
            except Exception as exc:
                notes.append(f"sanctuary case mint skipped: {exc}")
            if did:
                deed_ids.append(did)
                meta["deed_id"] = did
                _teach_table(conn, did, player_id, council_ids, start_min - 2 * 1440,
                             notes, extra_ids=(fug.id,))
            meta["case_id"] = case_id
            meta["church_name"] = church_name
            facts = [
                f"On {_date_words(deed_day)}, {fug.name} killed a man in a quarrel and fled into sanctuary at {church_name}.",
                f"A murder grievance stands on the court roll; both the lord and all {len(council_ids)} seated councillors know of it.",
                "While sanctuary holds, the hue halts; the council must weigh granting a pardon against letting them abjure the realm.",
            ]
            matter_id = f"sanctuary:{fug.id}"

        # -------------------------------------------------------- 8. liege_or_charter
        elif kind == "liege_or_charter":
            deed_day = start_ord - 2
            deed_min = start_min - 2 * 1440
            variant = meta.get("variant") or "geld"
            from db import finance_engine as fe
            _pid_f, top_held, liege_top, liege_holder = fe._player_top_and_liege(conn)
            top_tid = top_held or title_id
            if variant == "geld" and liege_top and top_tid:
                fstate = fe._load_state(conn)
                try:
                    assessed = int(fe._geld_assessment(conn, fstate) or 0)
                except Exception:
                    assessed = 0
                amount = max(240, assessed) if assessed > 0 else int(meta.get("geld_pence") or 420)
                fstate.setdefault("geld", {})["pending"] = {
                    "day": deed_day,
                    "amount": amount,
                    "title": top_tid,
                    "liege_title": liege_top,
                    "liege": liege_holder or "",
                }
                fe._save_state(conn, fstate)
                meta["geld_pence"] = amount
                meta["liege_id"] = liege_holder or ""
                line_override = describe("liege_or_charter", meta=meta)
                title_override = _default_title("liege_or_charter", meta)
                amt_s = _fmt_lsd(amount)
                did = _deeds.record(
                    conn, "subsidy_levied", liege_holder or player_id,
                    victim_id=player_id if liege_holder else "",
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    origin="opening", crime_key="",
                    text=f"On {_date_words(deed_day)}, a royal geld writ assessed {amt_s} upon {county_name}",
                    deed_id=f"deed_opening_geld_{top_tid}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    meta["deed_id"] = did
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440, notes)
                facts = [
                    f"On {_date_words(deed_day)}, a royal geld writ demanded {amt_s} from the chest of {county_name}.",
                    "The reeve will collect what he can within the month if the writ goes unanswered.",
                    f"Both the lord and all {len(council_ids)} seated councillors have seen the assessment.",
                ]
                matter_id = f"fiscal:{top_tid}:geld"
                notes.append(f"finance_state.geld.pending seeded ({amt_s})")
            else:
                meta["variant"] = "charter"
                line_override = describe("liege_or_charter", meta=meta)
                title_override = _default_title("liege_or_charter", meta)
                pet_id = ""
                place_name = county_name
                lib_key = "market"
                sum_d = 600
                try:
                    from db import petitions, town_liberties
                    town_liberties.deal_county(conn)
                    prows = _q(
                        conn,
                        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                        "WHERE s.type IN ['Settlement', 'Village'] "
                        "RETURN s.id, s.name, s.type ORDER BY s.type, s.id LIMIT 4",
                        {"c": county_id},
                    )
                    sid = ""
                    if prows:
                        sid, place_name = str(prows[0][0]), str(prows[0][1] or county_name)
                        lib_key = town_liberties._wanted(conn, sid, deed_day) or ""
                        if not lib_key:
                            for lk in ("market", "election", "fair", "farm"):
                                if lk == "fair" and not town_liberties.held(conn, sid, "market"):
                                    continue
                                if not town_liberties.held(conn, sid, lk):
                                    lib_key = lk
                                    break
                        if not lib_key:
                            lib_key = "farm"
                        try:
                            sum_d = int(town_liberties.offer_d(conn, sid, lib_key) or 600)
                        except Exception:
                            sum_d = 600
                        try:
                            farm_d = int(town_liberties.farm_offer_d(conn, sid) or 0) if lib_key == "farm" else 0
                        except Exception:
                            farm_d = 0
                    else:
                        farm_d = 0
                    # Find a living adult local petitioner in the town/county
                    # (never a child, never a foreign ruler, never player/councillor)
                    rulers = {
                        r[0] for r in _q(
                            conn,
                            "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                            "RETURN DISTINCT h.id",
                            {},
                        ) if r and r[0]
                    }

                    def _is_adult_dob(dob_val):
                        if not dob_val:
                            return True
                        try:
                            d0 = dob_val.date() if isinstance(dob_val, datetime.datetime) else dob_val
                            age_y = start_d.year - d0.year - ((start_d.month, start_d.day) < (d0.month, d0.day))
                            return age_y >= ADULT_AGE
                        except Exception:
                            return True

                    local_queries = []
                    if sid:
                        local_queries.append((
                            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "AND c.id <> $p AND coalesce(c.council_of, '') <> $p "
                            "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 24",
                            {"s": sid, "p": player_id},
                        ))
                        local_queries.append((
                            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
                            "<-[:LOCATED_IN]-(c:Character) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "AND c.id <> $p AND coalesce(c.council_of, '') <> $p "
                            "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 24",
                            {"s": sid, "p": player_id},
                        ))
                    if county_id:
                        local_queries.append((
                            "MATCH (ct:LocationNode {id: $ct})-[:CONTAINS]->(n:LocationNode)"
                            "<-[:LOCATED_IN]-(c:Character) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "AND c.id <> $p AND coalesce(c.council_of, '') <> $p "
                            "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 24",
                            {"ct": county_id, "p": player_id},
                        ))
                        local_queries.append((
                            "MATCH (ct:LocationNode {id: $ct})-[:CONTAINS]->(sub:LocationNode)"
                            "-[:CONTAINS]->(n:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "AND c.id <> $p AND coalesce(c.council_of, '') <> $p "
                            "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 24",
                            {"ct": county_id, "p": player_id},
                        ))
                    head_cid, head_name = "", "the town's spokesman"
                    for lq, lparams in local_queries:
                        try:
                            for cand_id, cand_nm, cand_dob in _q(conn, lq, lparams):
                                if not cand_id or cand_id in rulers:
                                    continue
                                if not _is_adult_dob(cand_dob):
                                    continue
                                head_cid = str(cand_id)
                                head_name = str(cand_nm or head_name)
                                break
                        except Exception:
                            continue
                        if head_cid:
                            break
                    if head_cid and sid:
                        ask_word = town_liberties.ASKS.get(lib_key, "a town charter")
                        matter_str = (f"{ask_word} for {place_name} "
                                      f"(offering {_fmt_lsd(sum_d)})" if sum_d > 0
                                      else f"{ask_word} for {place_name}")
                        why_str = (town_liberties.WHY.get(lib_key, "")
                                   .format(place=place_name, style="reeve"))
                        rec = petitions.open_petition(
                            conn, "liberty", head_cid, deed_day,
                            matter=matter_str, pid=player_id, target_cid=player_id,
                            check=False, in_person=True,
                            extra={"sid": sid, "liberty": lib_key,
                                   "sum_d": int(sum_d), "farm_d": int(farm_d),
                                   "place": place_name, "reason": why_str,
                                   "opening_hook": True},
                        )
                        if rec:
                            pet_id = rec["id"]
                            meta["petition_id"] = pet_id
                            meta["place_id"] = sid
                            meta["place_name"] = place_name
                            meta["liberty_key"] = lib_key
                            meta["sum_d"] = sum_d
                            meta["petitioner_id"] = head_cid
                            meta["petitioner_name"] = head_name
                            notes.append(f"liberty petition minted: {pet_id} ({place_name}, {lib_key})")
                except Exception as exc:
                    notes.append(f"charter petition seed skipped: {exc}")
                did = _deeds.record(
                    conn, "aid_asked", meta.get("petitioner_id") or player_id,
                    victim_id=player_id if meta.get("petitioner_id") else "",
                    fort_id=fort_id, county_id=county_id, minute=deed_min,
                    origin="opening", crime_key="",
                    text=f"On {_date_words(deed_day)}, townsmen of {place_name} petitioned for a charter",
                    deed_id=f"deed_opening_charter_{county_id or 'town'}",
                    teach_doers=True,
                )
                if did:
                    deed_ids.append(did)
                    meta["deed_id"] = did
                    _teach_table(conn, did, player_id, council_ids, start_min - 1 * 1440, notes)
                facts = [
                    f"On {_date_words(deed_day)}, the townsmen of {place_name} brought a petition for {lib_key} liberties.",
                    f"Leading burgesses stand ready to offer {_fmt_lsd(sum_d)} for the seal.",
                    "The council must advise whether to grant the charter for silver or keep the lord's tight hold.",
                ]
                matter_id = pet_id or "opening:liege_or_charter"

        # Persist final grounded metadata, deed_ids, matter_id, and facts back onto county blob
        updates = {
            "issue_meta": meta,
            "issue_deed_ids": deed_ids,
            "issue_matter_id": matter_id,
            "issue_facts": facts,
            **({"issue_make": pend} if pend else {}),
        }
        if line_override:
            updates["issue"] = line_override
            hook["line"] = line_override
        if title_override:
            updates["issue_title"] = title_override
            hook["title"] = title_override
        if kind_override:
            updates["issue_kind"] = kind_override
            hook["kind"] = kind_override
        if cast_override is not None:
            updates["issue_cast"] = cast_override
            hook["cast"] = cast_override
        hook["meta"] = meta
        hook["deed_ids"] = deed_ids
        hook["matter_id"] = matter_id
        hook["facts"] = facts
        _update_county_blob(conn, county_id, updates)
        if cleared:
            _clear_hook(conn, county_id, notes)
            realm.opening_hook = None
            out["cast"] = []

    except Exception as exc:
        notes.append(f"opening hook facts skipped: {exc}")
    for n in notes:
        _say(f"    * [opening] {n}")
    return out


# --- crime-flow FR1: the opening crime is MADE at the dawn of Day 2 -----------------

# The onboarding line the bearer's turn carries (orchestrator's text, data for the model's own
# words; never spoken as written).
ONBOARD_FACT = ("It is the lord's to choose: to open a case and have it looked into, to question "
                "people himself, or to let it lie.")
_DAWN = {"key": None}           # (id(conn), day) last checked: a pulse reads the blob once a day


def _predicted_deed(kind, player_id, meta):
    """The deed id the dealt kind will be made under (the makers' own keyed ids), so a reader of
    the forged world can name it before it exists. A fall-through at the making changes it."""
    if kind == "steward_skim":
        return f"deed_opening_skim_{(meta or {}).get('steward_id') or ''}"
    from db import opening_crimes as _oc
    tag = {"chest_short": "chest", "strongbox_forced": "strongbox",
           "chamber_theft": "chamber"}.get(kind, kind)
    return f"deed_opening_{tag}_{_oc._h(player_id)}"


def _keep_built(conn, fort_id):
    """Has the seat keep its rooms yet (built on the lord's first walk into it)?"""
    if not fort_id:
        return False
    return bool(_q(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->(r:LocationNode) "
                         "WHERE r.type = 'Room' RETURN r.id LIMIT 1", {"f": fort_id}))


def _make_skim(conn, c):
    """The steward's skim, made true on Day 2 (as the whodunnits are): the coin leaves the chest
    for his purse in the night of Day 1-2, the chancellor's count finds it on Day 2 at 16:00
    (he alone learns it then, 'evidence'), and audit_last carries the finding his Day-3 walk-up
    brings (finance_elbow.pending_ask). -> the opening_crimes.make shape, or None."""
    from db import deeds as _deeds
    from db import officer_missions as om
    pid, tid, notes = c["pid"], c["title_id"], c["notes"]
    meta = dict(c.get("meta") or {})
    s = int(c["start_ord"])
    st_id = str(meta.get("steward_id") or "")
    if st_id and om.seat_holder(conn, pid, "steward") != st_id:
        st_id = ""
    st_id = st_id or om.seat_holder(conn, pid, "steward")
    aud_id = om.seat_holder(conn, pid, "chancellor")
    if not st_id or not aud_id or aud_id == st_id or not tid:
        notes.append("steward_skim: no steward, chancellor or chest to make it with")
        return None
    nm = {r[0]: str(r[1] or "") for r in _q(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                                  "RETURN c.id, c.name", {"ids": [st_id, aud_id]})}
    st_name, aud_name = nm.get(st_id) or "the steward", nm.get(aud_id) or "the chancellor"
    deed_day = s + 1
    deed_min = deed_day * 1440 + 2 * 60          # the night of Day 1-2
    find_min = deed_day * 1440 + 16 * 60         # the chancellor's count, Day 2 afternoon
    pence = int(meta.get("pence") or 360)
    moved = 0
    try:
        from db import purse as _purse
        moved = _purse.transfer(
            conn, (_purse.TITLE, tid), (_purse.CHAR, st_id), pence,
            "Drawn for the household's needs", partial=True,
            key=f"opening_skim_{st_id}", by=st_id, day_ord=deed_day)
        if int(moved or 0) > 0:     # an empty chest keeps the rolled sum (never "0d")
            pence = int(moved)
    except Exception as exc:
        notes.append(f"skim coin move skipped: {exc}")
    meta.update(pence=pence, steward_id=st_id, steward_name=st_name,
                seat=meta.get("seat") or "Steward")
    amt_s = _fmt_lsd(pence)
    did = _deeds.record(
        conn, "embezzlement", st_id, victim_id=pid,
        fort_id=c["fort_id"], county_id=c["county_id"], minute=deed_min, origin="opening",
        text=(f"On {_date_words(datetime.date.fromordinal(deed_day))}, {aud_name}'s count of the "
              f"chest found {amt_s} missing under {st_name}'s stewardship"),
        # the treasury's own skim tags (finance_audit.skim_deeds_of; Neon 11-22)
        ref_id=f"treasury_{tid}", facts=[f"pence:{int(pence)}"],
        deed_id=f"deed_opening_skim_{st_id}", teach_doers=True)
    if not did:
        notes.append("steward_skim: the deed was not recorded")
        return None
    try:
        from db import case_trail as _ct, purse as _pu
        from db import finance_audit as _fau
        _rec = {"mode": "booked_as", "entered": int(moved or 0), "known_by": [aud_id]}
        _led = _pu.keyed_ledger_id(tid, deed_day, f"opening_skim_{st_id}")
        if _pu.ledger_exists(conn, _led):
            _rec["ledger_ids"] = [_led]
        _ct.lay(conn, did, "steward_skim", place=c["fort_id"], room=_fau.chest_room(conn, tid),
                minute=deed_min, record=_rec, means=_fau.chest_means(conn, tid, pid))
    except Exception as exc:
        notes.append(f"skim trail skipped: {exc}")
    try:
        # the auditor holds the proof from his count on Day 2 (Neon [2]); nobody else is told
        _deeds.learn(conn, aud_id, did, "evidence", minute=find_min, feel=False, queue=False,
                     sctx={"backfill": True}, belief="believed")
    except Exception as exc:
        notes.append(f"skim teaching skipped: {exc}")
    try:
        from db import finance_engine as fe
        fstate = fe._load_state(conn)
        fstate.setdefault("audit_last", {})[tid] = {
            "found": True, "total_pence": pence, "heard": False, "steward_id": st_id,
            "by": aud_id, "day": deed_day, "deed_id": str(did)}
        fe._save_state(conn, fstate)
    except Exception as exc:
        notes.append(f"audit_last seed skipped: {exc}")
    date_f = _date_words(datetime.date.fromordinal(deed_day))
    facts = [f"On {date_f}, {aud_name}, the chancellor, counted the chest and found {amt_s} missing under {st_name}, the steward.",
             f"The shortfall is documented in the rolls; {aud_name} brought it to the lord.",
             f"The council can move to dismiss {st_name} as steward and press the embezzlement charge in court."]
    notes.append(f"steward_skim: {amt_s} drawn by {st_id[:8]}; {aud_id[:8]} found it on Day 2")
    return {"kind": "steward_skim", "deed_id": did, "facts": facts,
            "cast": [{"id": st_id, "role": "a"}], "meta": meta,
            "matter_id": f"fiscal:{tid}:skim_found",
            "line": describe("steward_skim", st_name, sa=meta["seat"], meta=meta),
            "title": _default_title("steward_skim", meta)}


def _pending_blob(conn):
    """(county_id, blob) of the lord's county that carries the dealt crime (`issue_make`): the
    seat's county the forge wrote it to (a Duke's seat COUNT title), else the reader's county."""
    try:
        for lid, raw in _q(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->"
                                 "(l:LocationNode) WHERE 'Player' IN p.roles RETURN DISTINCT l.id, l.blob "
                                 "ORDER BY l.id"):
            b = _as_blob(raw)
            if isinstance(b, dict) and isinstance(b.get("issue_make"), dict):
                return str(lid), b
    except Exception:
        pass
    cid, _cn, b = _player_county_blob(conn)
    return cid, b


def make_pending(conn, day_ord=None):
    """crime-flow FR1: MAKE the dealt opening crime, once, at the dawn of Day 2 (the Day-2 seeding
    of the keep, or the first pulse on Day 2). The dealt kind first; if it cannot be made, the
    other whodunnits, then the steward's skim; if none can, the hook is cleared and the county
    keeps its own line. Idempotent: `issue_make.done` is stamped BEFORE anything is made, so a
    replayed day makes nothing twice. Never raises. -> True when it made (or cleared) the hook."""
    try:
        county_id, blob = _pending_blob(conn)
        mk = blob.get("issue_make") if isinstance(blob, dict) else None
        if not county_id or not isinstance(mk, dict) or mk.get("done"):
            return False
        kind = blob.get("issue_kind")
        if kind not in CRIME_KINDS:
            return False
        if day_ord is None:
            gd = _game_day(conn)
            day_ord = gd.toordinal() if gd else 0
        if int(day_ord) < int(mk.get("day") or 0):
            return False
        prow = _q(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        pid = str(prow[0][0]) if prow else ""
        if not pid:
            return False
        title_id, _c2, county_name, fort_id = _player_context(conn, None, pid)
        if int(day_ord) <= int(mk.get("day") or 0) and not _keep_built(conn, fort_id):
            return False            # the keep is not built yet: wait (at most to Day 3)
        _update_county_blob(conn, county_id, {"issue_make": dict(mk, done=int(day_ord))})
    except Exception as exc:
        print(f"[opening] crime making skipped: {exc}")
        return False
    notes = []
    meta = dict(blob.get("issue_meta") or {}) if isinstance(blob.get("issue_meta"), dict) else {}
    c = {"pid": pid, "title_id": title_id, "county_id": county_id, "county_name": county_name,
         "fort_id": fort_id, "start_ord": int(mk.get("start_ord") or int(day_ord) - 1),
         "meta": meta, "notes": notes}
    made = None
    try:
        from db import opening_crimes as _oc
        from db import deeds as _deeds
        _deeds.configure(conn)
        tries = (["steward_skim", "whodunnit"] if kind == "steward_skim"
                 else ["whodunnit", "steward_skim"])
        for t in tries:
            if t == "steward_skim":
                made = _make_skim(conn, dict(c, meta=meta if kind == "steward_skim" else {}))
            else:
                made = _oc.make(conn, kind if kind in WHODUNNIT_KINDS else _oc.ORDER[0],
                                dict(c, meta=meta if kind in WHODUNNIT_KINDS else {}))
            if made:
                break
    except Exception as exc:
        notes.append(f"opening crime making failed: {exc}")
        made = None
    if not made:
        _clear_hook(conn, county_id, notes)
    else:
        mk_kind = made["kind"]
        new_meta = dict(made["meta"])
        for k in ("title_id", "county_id", "county_name"):
            new_meta.setdefault(k, c[k])
        updates = {"issue_meta": new_meta, "issue_deed_ids": [made["deed_id"]],
                   "issue_facts": list(made["facts"]), "issue_cast": list(made["cast"]),
                   "issue_kind": mk_kind}
        if mk_kind == "steward_skim":
            updates.update(issue_matter_id=made["matter_id"], issue=made["line"],
                           issue_title=made["title"])
        else:
            # the brought crime's own card (matters._adapt_deeds, `deed:<id>`) is the native one
            # the opening adapter elevates (matters._adapt_opening_hook_kind._find_native)
            updates.update(issue_matter_id=f"deed:{made['deed_id']}",
                           issue=describe(mk_kind, new_meta.get("victim_name") or "",
                                          sa=new_meta.get("seat") or None, meta=new_meta),
                           issue_title=_default_title(mk_kind, new_meta))
        _update_county_blob(conn, county_id, updates)
    for n in notes:
        print(f"[opening] {n}")
    return True


def dawn_pass(conn, now_min):
    """Cheap, every pulse (finance_elbow.sweep_holds) and every seeded day of the seat keep
    (council_session.seed_day): makes the dealt opening crime on Day 2. Reads the county blob at
    most once per game day per connection unless still waiting."""
    try:
        day = int(now_min) // 1440
        key = (id(conn), day)
        if _DAWN["key"] == key:
            return False
        from db.world_start import START_DATE
        if day < START_DATE.toordinal() + 1:
            return False
        made = make_pending(conn, day)
        try:
            _cid, b = _pending_blob(conn)
            mk = (b or {}).get("issue_make")
            if not isinstance(mk, dict) or mk.get("done"):
                _DAWN["key"] = key          # nothing left to wait for today
        except Exception:
            pass
        return made
    except Exception as exc:
        print(f"[opening] dawn pass skipped: {exc}")
        return False

