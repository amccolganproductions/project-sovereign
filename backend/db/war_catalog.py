"""
war_catalog.py — the casus belli catalog (war epic, M0).

Catalog-in-code in the religion_catalog tradition: every lawful cause of
war is data here, and war_engine is an interpreter over it. A CB entry:

  id          — stable key, part of deterministic war ids
  name        — chronicle phrase ("an old claim", never a mechanic name)
  base_p      — weekly declaration probability before modifiers
  truce_days  — TRUCE_WITH duration minted at peace
  holy        — routes through the religion fervor gates
  valid(conn, ctx, atk_top, def_top)
              — returns [] or a list of openings:
                {"goal_title": tid, "claimant_cid": cid-or-""}
  terms       — {"attacker": [ops], "defender": [ops], "white": [ops]}
                interpreted by war_engine._apply_terms. Ops are dicts:
                  {"op": "gold_pct", "loser": "defender"|"attacker",
                   "pct": 0.25, "cap_x": 12000}      # cap = cap_x × tier rank
                  {"op": "transfer_de_facto"}       # goal_title -> winner top
                  {"op": "transfer_title"}          # goal_title -> claimant
                  {"op": "depose_to_heir"}          # loser top's holder steps down
                  {"op": "convert_state_religion"}  # loser top -> winner faith
                  {"op": "release_prisoners"}       # PRISONER_OF of this war

Validity predicates read the graph through ctx (a war_engine.WarContext),
which caches realm subtrees, county borders, rulers and faiths for the
evaluation day — predicates themselves stay pure and probe-testable.
"""

from db import religion_catalog

# tolerance rungs (religion_catalog): 4 same .. 1 hostile, 0 anathema
TOL_HOSTILE = 1

HOLY_FERVOR_MIN = 70


# ---------------------------------------------------------------------------
# Validity predicates
# ---------------------------------------------------------------------------

def _valid_border_raid(conn, ctx, atk_top, def_top):
    """A county of ours borders a county of theirs: the oldest cause there is."""
    pair = ctx.border_pair(atk_top, def_top)
    if not pair:
        return []
    _our_county, their_county = pair
    return [{"goal_title": their_county, "claimant_cid": ""}]


def _valid_de_jure(conn, ctx, atk_top, def_top):
    """A title that is de jure ours answers, in fact, to them."""
    out = []
    subtree = ctx.de_jure_subtree(atk_top)
    # world-titles: when the defender's own top is itself in our de jure
    # subtree (an independent duchy of our kingdom), the grievance is the
    # WHOLE of it - never one of its counties ripped out first because
    # 'title_county_*' sorts before 'title_duchy_*'.
    if def_top != atk_top and def_top in subtree and \
            ctx.realm_top(def_top) == def_top:
        return [{"goal_title": def_top, "claimant_cid": ""}]
    for tid in subtree:
        if tid == atk_top:
            continue
        if ctx.realm_top(tid) == def_top:
            out.append({"goal_title": tid, "claimant_cid": ""})
    return out[:1]  # one grievance at a time


def _valid_claim(conn, ctx, atk_top, def_top, kinds):
    """A claimant of our realm holds a living claim, of one of `kinds`, on a
    title of theirs. 'Of our realm' = holds any title in atk_top's subtree (a
    duke pressing his own claim is of his duchy even when a king stands
    above him). The one predicate behind cb_succession (blood), cb_claim (the
    officers' missions, de jure right) and cb_holy_war's 'holy' alternative."""
    out = []
    def_realm = set(ctx.members(def_top))
    for claimant, tid, kind, expires in ctx.claims():
        if kind not in kinds or (expires and expires < ctx.day_ord):
            continue
        if tid not in def_realm:
            continue   # 'a title of theirs' = in the DEFENDER'S subtree,
            #            not realm_top-equal (dukes under kings again)
        if not ctx.char_in_realm(claimant, atk_top):
            continue
        out.append({"goal_title": tid, "claimant_cid": claimant})
    return out[:1]


def _valid_succession(conn, ctx, atk_top, def_top):
    """A claimant of our realm holds a living claim of blood on a title of
    theirs."""
    return _valid_claim(conn, ctx, atk_top, def_top, ("succession",))


# The kinds cb_claim presses: the officers' missions mint 'fabricated' and
# 'forged' (officer_missions.py); 'de_jure' is minted by holding land.
CLAIM_KINDS = ("fabricated", "forged", "de_jure")


def _valid_claim_cb(conn, ctx, atk_top, def_top):
    return _valid_claim(conn, ctx, atk_top, def_top, CLAIM_KINDS)


def _holds_holy_claim(conn, ctx, atk_top, def_top):
    """Our realm holds a living 'holy' claim (a sanctified cause) on a title
    of theirs."""
    return bool(_valid_claim(conn, ctx, atk_top, def_top, ("holy",)))


def _valid_excommunicated(conn, ctx, atk_top, def_top):
    """Their ruler stands outside the church we both answer to."""
    atk_faith, def_faith = ctx.faith_of(atk_top), ctx.faith_of(def_top)
    if not atk_faith or atk_faith != def_faith:
        return []
    if not ctx.ruler_excommunicated(def_top) or ctx.ruler_excommunicated(atk_top):
        return []
    return [{"goal_title": def_top, "claimant_cid": ""}]


def _valid_holy_war(conn, ctx, atk_top, def_top):
    """Our pulpits are at white heat, and their faith is hateful to ours."""
    atk_faith, def_faith = ctx.faith_of(atk_top), ctx.faith_of(def_top)
    if not atk_faith or not def_faith or atk_faith == def_faith:
        return []
    if ctx.fervor_of(atk_faith) < HOLY_FERVOR_MIN \
            and not _holds_holy_claim(conn, ctx, atk_top, def_top):
        return []   # white heat in the pulpits, OR a sanctified cause
    try:
        # legacy faiths never wage it (old-world display ids). P6: the Moon and
        # atheism are no longer legacy; a secret_only faith (atheism) still
        # raises no crusade - it has no pulpits - but is a valid TARGET: the
        # anathema ranking below makes every other faith's holy war lawful.
        _atk = religion_catalog.get(atk_faith)
        if _atk.get("legacy") or _atk.get("secret_only"):
            return []
        tol = religion_catalog.tolerance(atk_faith, def_faith)
    except Exception:
        return []
    if tol > TOL_HOSTILE:
        return []
    return [{"goal_title": def_top, "claimant_cid": ""}]


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------

def _valid_independence(conn, ctx, atk_top, def_top):
    """Open only when the attacker is a DIRECT de facto vassal of the
    defender (military options). One opening: the liege's own seat."""
    try:
        if ctx._liege.get(atk_top) != def_top:
            return []
    except Exception:
        return []
    return [{"goal_title": def_top, "claimant_cid": ""}]


DEMAND_FEALTY_RATIO = 2.0
# The AI demands fealty only when BOTH its boldness and its ambition reach this
# (temperament values, -100..100): "the bold and ambitious only" (plan 3.3).
DEMAND_FEALTY_MIN_AXIS = 20


def _valid_demand_fealty(conn, ctx, atk_top, def_top):
    """A neighbour (a shared border, the raid's own test) of another realm,
    not already our de facto vassal, whom we out-count two to one: we
    demand he kneel and keep his title. The goal is his seat."""
    if ctx.realm_top(atk_top) == ctx.realm_top(def_top):
        return []
    if ctx._liege.get(def_top) == atk_top:
        return []
    # world-titles W3: independent counts and dukes are realms now; only a
    # HIGHER title may demand fealty (a count cannot make a count kneel).
    from db import death_engine as _de_t
    if (_de_t.TIER_ORDER.get(ctx._title.get(atk_top, ("",))[0], 0)
            <= _de_t.TIER_ORDER.get(ctx._title.get(def_top, ("",))[0], 0)):
        return []
    if not ctx.border_pair(atk_top, def_top):
        return []
    from db import war_engine
    ratio = war_engine.perceived_ratio(conn, atk_top, def_top, ctx)
    if ratio is None or ratio < DEMAND_FEALTY_RATIO:
        return []
    return [{"goal_title": def_top, "claimant_cid": ""}]


CBS = {
    "cb_demand_fealty": {
        "name": "a demand for fealty",
        # Player-usable in wave 1. Realm Statecraft wave 3 (Argon F12): the AI
        # presses it too, but war_engine._evaluate_realm rolls it ONLY for a
        # bold and ambitious ruler (DEMAND_FEALTY_MIN_AXIS below); keep this
        # at or under 0.04 - the decade gate's wars/yr is sensitive to it.
        "base_p": 0.04,
        "truce_days": 1825,
        "holy": False,
        "valid": _valid_demand_fealty,
        "terms": {
            "attacker": [{"op": "transfer_de_facto"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.20, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_border_raid": {
        "name": "a matter of the border",
        # M11 FINAL halved this from .010; realm statecraft wave 1 restored
        # the war rate after Military Options spread realm strengths out.
        # 2026-10-14: every AI cause's base_p is x2.4 of the wave-1 retune (x24 of
        # its M11 value) with the strength gate back at 0.8, spread per ruler
        # by temperament (war_engine.war_appetite); 2.6 wars/yr measured on
        # the master world decade.
        "base_p": 0.12,
        # One year, by the user's decision (2026-10-14); do not tune.
        "truce_days": 365,
        "holy": False,
        "valid": _valid_border_raid,
        "terms": {
            "attacker": [{"op": "gold_pct", "loser": "defender",
                          "pct": 0.25, "cap_x": 12000}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.15, "cap_x": 12000}],
            "white": [],
        },
        # world-titles wave 3 (R1): declared by a ruler's own door (the AI's
        # week, his ambition, the player's seal) a border matter is a RAID -
        # a raiding party of his own men, weeks not seasons, no siege, no
        # title (war_engine: RAID_* knobs, _is_raid). A won raid carries off
        # what its riders can carry from the raided county (raid_loot: the
        # folk's coin and the county's grain, MOVED, never minted) instead of
        # a quarter of the enemy's chest. `terms` stays the cause's treaty
        # terms: a priced peace, a sealed ultimatum and a war declared bare
        # (probe fixtures, wars declared before wave 3) still use them.
        "raid": True,
        "raid_terms": {
            "attacker": [{"op": "raid_loot"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.15, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_de_jure": {
        "name": "an old right of fealty",
        "base_p": 0.145,
        "truce_days": 1825,
        "holy": False,
        "valid": _valid_de_jure,
        "terms": {
            "attacker": [{"op": "transfer_de_facto"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.20, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_succession": {
        "name": "a claim of blood",
        "base_p": 0.145,
        "truce_days": 1825,
        "holy": False,
        "valid": _valid_succession,
        "terms": {
            "attacker": [{"op": "transfer_title"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.20, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_claim": {
        "name": "a claim pressed",
        # Realm Statecraft wave 3 (Argon F12): AI councillors fabricate claims
        # since wave 2 (AI missions), and the AI presses them. Valid only where
        # a fabricated, forged or de jure claim of the attacker's realm stands
        # on a title of the defender's, so the rate is the blood claim's.
        "base_p": 0.145,
        "truce_days": 1825,
        "holy": False,
        "valid": _valid_claim_cb,
        "terms": {
            "attacker": [{"op": "transfer_title"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.20, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_independence": {
        "name": "the breaking of an oath",
        # Military options / OI-3032: a vassal against his OWN liege. Rolled by
        # war_engine._evaluate_private_vassal only when deeply hostile and
        # solvent, under MAX_CONCURRENT_PRIVATE_WARS. The goal is the liege's
        # seat: victory stamps the title independent (DE_JURE stays); defeat
        # costs gold, liege opinion (-40), and 90 days as hostage (OI-3039).
        "base_p": 0.03,
        "truce_days": 1825,
        "holy": False,
        "valid": _valid_independence,
        "terms": {
            "attacker": [{"op": "independence"}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.25, "cap_x": 12000},
                         {"op": "rebel_hostage", "days": 90, "opinion": -40}],
            "white": [],
        },
    },
    "cb_excommunicated": {
        "name": "a soul cast out of the church",
        "base_p": 0.19,
        "truce_days": 1825,
        "holy": False,   # church-flavored, but fervor doesn't gate or settle it
        "valid": _valid_excommunicated,
        "terms": {
            "attacker": [{"op": "depose_to_heir"},
                         {"op": "gold_pct", "loser": "defender",
                          "pct": 0.25, "cap_x": 12000}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.25, "cap_x": 12000}],
            "white": [],
        },
    },
    "cb_holy_war": {
        "name": "holy war",
        "base_p": 0.19,
        "truce_days": 2555,
        "holy": True,
        "valid": _valid_holy_war,
        "terms": {
            "attacker": [{"op": "convert_state_religion"},
                         {"op": "gold_pct", "loser": "defender",
                          "pct": 0.25, "cap_x": 12000}],
            "defender": [{"op": "gold_pct", "loser": "attacker",
                          "pct": 0.25, "cap_x": 12000}],
            "white": [],
        },
    },
}

# Every peace, whatever the cause, frees this war's prisoners.
for _cb in CBS.values():
    for _key in ("terms", "raid_terms"):
        if _key not in _cb:
            continue
        for _side in ("attacker", "defender", "white"):
            _terms = _cb[_key][_side]
            if not any(t.get("op") == "release_prisoners" for t in _terms):
                _terms.append({"op": "release_prisoners"})


def get(cb_id):
    return CBS[cb_id]


def is_raid(cb_id):
    """Is this cause a raid when a ruler declares it (world-titles R1)?"""
    return bool((CBS.get(cb_id) or {}).get("raid"))


def all_ids():
    return sorted(CBS.keys())


# ---------------------------------------------------------------------------
# Just and unjust causes (Realm Statecraft 1.7): how loud the world's
# feeling about a declaration is. Every stake weight of a declared_war deed
# (war_deeds.stake) is scaled by this: a just cause moves hearts less
# (everyone saw it coming), an unjust one more. cb_holy_war is just only
# against an excommunicated ruler (justice_scale).
# ---------------------------------------------------------------------------

JUST, UNJUST = 0.6, 1.4
CAUSE_JUSTICE = {
    "cb_de_jure": JUST,
    "cb_succession": JUST,
    "cb_independence": JUST,
    "cb_excommunicated": JUST,
    "cb_holy_war": 1.0,           # JUST against an excommunicated ruler only
    "cb_border_raid": UNJUST,
    "cb_claim": UNJUST,           # a fabricated claim
    "cb_demand_fealty": UNJUST,
}


def justice_scale(cb_id, defender_excommunicated=False):
    if cb_id == "cb_holy_war" and defender_excommunicated:
        return JUST
    return CAUSE_JUSTICE.get(cb_id, 1.0)
