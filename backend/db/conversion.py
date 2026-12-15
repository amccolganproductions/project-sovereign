"""conversion.py - ASKING A SOUL TO TAKE YOUR FAITH, and the player taking his people's (CONVERSION epic V3).

Plan: ~/.claude/plans/conversion.md sections 2-C3 / 2-C7, 5 ("C3 contract") and 6 (C7). The user's rules:
NO REFEREES - the asked soul decides in its OWN turn (the mind lane's `conversion_proposal`, db/contracts.py), a
thin soul / no model / a stale entry by the RULES answer written here; the player acts by chips only.

WHAT LIVES WHERE
  * the contract kind `conversion` (db/contracts.py): a DIRECT two-party contract, asker -> asked, no guardian
    rows, not appealable; a ruler may be asked. Present (parley) or by letter. Made through `ask` below (the
    NPC door - V4's proselytisers call it) or through the player's offer `conversion` (offers.py).
  * the graph-level conversion helper: db/religion_mechanics.py `convert_soul` (follow + piety reset +
    excommunication cleared + religion.reprice_faith + a `converted` deed; no clergy_near gate).
  * HERE: eligibility (`ask_check`), the rules answer (`rules_score` / `rules_answer`), the facts the asked soul's
    turn is built from (`ask_facts`), the NPC door (`ask`), and C7's player half (`take_people_faith_check` /
    `take_people_faith`).

NOTHING HERE WRITES A LINE A SOUL SPEAKS OR A DIRECTIVE A MODEL READS. The strings are refusal reasons, the
`why` tokens of a refusal (fixed narration of the terms, UI) and the chips' result lines.

POST-COMMIT ONLY: `take_people_faith` and a sealed ask mint a deed (it may run DDL, Kuzu law 4).
"""
import datetime

from db import diplomacy as dp
from db import religion
from db import religion_catalog as catalog

KIND = "conversion"
REFUSAL_HOLD_DAYS = 90            # an asker who was refused does not ask the same soul again for this long
PEOPLE_UNREST_DROP = -10          # C7: one time, in each county whose folk majority keeps the faith he takes
FOLK_MIN_SAMPLE = 10              # souls sampled before a "folk majority" means anything

# the rules answer's weights (score >= 0 accepts); every part is a named term so a probe can read them
BASE = -30
ZEAL_NEVER = -100                  # the Zealous never
CYNICAL = 20
LIEGE_PULL = 25
SPOUSE_PULL = 25
COUNTY_WITH_ASKER = 12
COUNTY_WITH_HIS_OWN = -6


def _rows(conn, q, p=None):
    return religion._rows(conn, q, p)


def _one(conn, q, p=None):
    return religion._one(conn, q, p)


def _day(conn, day=None):
    return dp._today(conn) if day is None else int(day)


def _faith_name(rid):
    return (catalog.CATALOG.get(catalog.resolve_id(rid or "")) or {}).get("name", rid or "")


# ---------------------------------------------------------------------------
# eligibility
# ---------------------------------------------------------------------------

def pair_contracts(conn, asker, target):
    """[(inst, contract)] of every conversion contract asker -> target the diplomacy store still holds."""
    from db import contracts
    out = []
    for inst in (dp.load_state(conn).get("instruments") or {}).values():
        if not isinstance(inst, dict) or inst.get("kind") != KIND:
            continue
        c = contracts.contract_of(inst)
        if c and c.get("proposer") == asker and c.get("counterparty") == target:
            out.append((inst, c))
    return out


def is_clergy(conn, cid):
    """Clergy of a faith do not convert (their livelihood IS the faith; when a county flips its clergy are
    replaced, not converted - conversion.md section 2 C8). True for a soul who wears a clergy role."""
    from db import conversion_missions as cm
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return bool(row and cm._is_clergy(row[0], cm._clergy_words()))


def ask_check(conn, asker, target, day=None):
    """(why_not | None, detail): may `asker` ask `target` to take his faith now? One rule store for the
    player's offer chip (offer_eligibility) and the NPC door (`ask`). detail: {faith, faith_name,
    their_faith, their_faith_name}. The target keeps ANOTHER faith, is not a child, and the asker's own
    faith is professed (a soul who keeps one in secret cannot preach it: the player declares it first)."""
    from db import ages, contracts
    day = _day(conn, day)
    if not asker or not target or asker == target:
        return "you cannot ask that of yourself", {}
    for cid in (asker, target):
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
        if not row or row[0]:
            return "the dead are not asked", {}
    mine, _n = religion.religion_of(conn, asker)
    if religion.secret_religion_of(conn, asker):
        return "you keep a faith in secret: profess it openly before you ask another to take it", {}
    if not mine:
        return "you profess no faith to ask them to take", {}
    mine = catalog.resolve_id(mine)
    theirs, _n = religion.religion_of(conn, target)
    theirs = catalog.resolve_id(theirs) if theirs else ""
    det = {"faith": mine, "faith_name": _faith_name(mine),
           "their_faith": theirs, "their_faith_name": _faith_name(theirs) if theirs else ""}
    if theirs == mine:
        return "they already keep your faith", det
    age = contracts._age(conn, target, day)
    if ages.is_minor(age) or contracts._regent_guardian(conn, target):
        return "a child is not asked to change faith", det
    if is_clergy(conn, target):
        return "a holy man does not forsake the altar", det
    for _inst, c in pair_contracts(conn, asker, target):
        if c.get("state") == contracts.OPEN:
            return "you have already asked them", det
        # the hold is for the FAITH that was refused: an asker who has since changed his own is a new ask
        if (c.get("state") == "refused" and day - int(c.get("ended_day") or 0) < REFUSAL_HOLD_DAYS
                and catalog.resolve_id(((c.get("detail") or {}).get("faith")) or mine) == mine):
            return "they gave you their answer not long since", det
    return None, det


# ---------------------------------------------------------------------------
# the rules answer (a thin soul, no model, a stale turn)
# ---------------------------------------------------------------------------

def rules_score(conn, asker, target, day, faith=None):
    """(score, parts, never): the asked soul's reckoning, by rule. `parts` names every term:
      zeal (the Zealous never: `never` True), cynical, piety (the devout resist, the lax bend),
      regard (his opinion / esteem / trust of the asker), tolerance (his faith's view of the asker's and
      the asker's of his), liege / spouse (the asker is the one he answers to, or his bed-fellow),
      county (the faith of the land he lives in). A keyed jitter, fixed for REFUSAL_HOLD_DAYS, breaks ties."""
    from db import contracts, deeds, lieges, life_deeds
    new = catalog.resolve_id(faith or religion.religion_of(conn, asker)[0] or "")
    old_raw = religion.religion_of(conn, target)[0]
    old = catalog.resolve_id(old_raw) if old_raw else ""
    traits, values, _age, _f = deeds._sheet(conn, {"id": f"conv|{asker}|{target}"}, target)
    poles = traits | values
    parts = {"base": BASE}
    if is_clergy(conn, target):
        parts["clergy"] = ZEAL_NEVER           # a priest does not forsake the altar
        return sum(parts.values()), parts, True
    if "Zealous" in poles:
        parts["zeal"] = ZEAL_NEVER
        return sum(parts.values()), parts, True
    if "Cynical" in poles:
        parts["cynical"] = CYNICAL
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": target})
    parts["piety"] = round((50 - int(row[0] if row else 50)) * 0.5, 2)
    parts["regard"] = round(contracts._score(conn, target, asker, "OPINION_OF") * 0.35
                            + contracts._score(conn, target, asker, "ESTEEM_OF") * 0.15
                            + contracts._score(conn, target, asker, "TRUST_OF") * 0.1, 2)
    if old and new and old != new:
        parts["tolerance"] = ((catalog.tolerance(old, new) - 2) * 8
                              + (catalog.tolerance(new, old) - 2) * 3)
    try:
        if lieges.ruler_of_subject(conn, target) == asker:
            parts["liege"] = LIEGE_PULL
    except Exception:
        pass
    try:
        from db import religion_mechanics as rm
        if asker in rm.spouses_of(conn, target):
            parts["spouse"] = SPOUSE_PULL
    except Exception:
        pass
    try:
        here = life_deeds.location_of(conn, target)
        land = catalog.resolve_id(religion.county_faith(conn, here)) if here else ""
        if land and land == new:
            parts["county"] = COUNTY_WITH_ASKER
        elif land and land == old:
            parts["county"] = COUNTY_WITH_HIS_OWN
    except Exception:
        pass
    parts["jitter"] = round((religion.h01(f"conv|{asker}|{target}|{new}|{int(day) // REFUSAL_HOLD_DAYS}")
                             - 0.5) * 10, 2)
    return sum(parts.values()), parts, False


def rules_answer(conn, asker, target, day, faith=None):
    """('accepted' | 'refused', why): the rules answer. `why` is a plain phrase for a refusal ('' when
    accepted) - the term that weighed heaviest against."""
    score, parts, never = rules_score(conn, asker, target, day, faith)
    if never:
        return "refused", "holds fast to their own faith"
    if score >= 0:
        return "accepted", ""
    worst = min((k for k in parts if k not in ("base", "jitter")), key=lambda k: parts[k], default="")
    return "refused", {"piety": "holds fast to their own faith",
                       "regard": "has no love for the one who asks",
                       "tolerance": "counts that faith no friend of theirs",
                       "county": "lives where their own faith is kept"}.get(worst, "will not change faith")


def ask_facts(conn, asker, target, day, faith=None):
    """The FACTS the asked soul's own turn is built from, as DATA (the prompt text itself is Opus's,
    contracts._build_conversion_proposal): {asker, faith, faith_name, their_faith, their_faith_name,
    liege, spouse, land_faith, land_faith_name, parts, lean}."""
    score, parts, never = rules_score(conn, asker, target, day, faith)
    new = catalog.resolve_id(faith or religion.religion_of(conn, asker)[0] or "")
    old = religion.religion_of(conn, target)[0] or ""
    from db import life_deeds
    here = life_deeds.location_of(conn, target)
    land = catalog.resolve_id(religion.county_faith(conn, here)) if here else ""
    return {"asker": asker, "faith": new, "faith_name": _faith_name(new),
            "their_faith": old, "their_faith_name": _faith_name(old),
            "liege": "liege" in parts, "spouse": "spouse" in parts,
            "land_faith": land, "land_faith_name": _faith_name(land) if land else "",
            "parts": parts, "lean": "refused" if (never or score < 0) else "accepted"}


# ---------------------------------------------------------------------------
# the NPC door
# ---------------------------------------------------------------------------

def ask(conn, asker, target, via="present", day=None):
    """`asker` asks `target` to take his faith - the door V4's proselytisers (and any NPC) use. via
    'present' (face to face: the asked soul answers today, or on his own turn) | 'letter' (rides the post).
    The SAME contract the player's offer makes (offers._dispatch_contract, kind 'conversion'): the asked
    soul answers in its own mind-lane turn (enriched) or by the rules answer. -> offers' result dict
    ({ok, status, contract_id, contract_state, reason, lines})."""
    why, det = ask_check(conn, asker, target, day)
    if why:
        return {"ok": False, "status": "refused", "kind": KIND, "reason": why, "lines": []}
    from db import offers
    today = _day(conn, day)
    return offers._dispatch_contract(conn, asker, target, KIND, det, {},
                                     "letter" if via == "letter" else "parley",
                                     datetime.date.fromordinal(today), today)


# ---------------------------------------------------------------------------
# C7, the player half: take your people's faith
# ---------------------------------------------------------------------------
# The folk's faith is faith_policy's monthly tally (the stored count, lazily counted on first read),
# and "the folk keep a faith" means a STRICT majority: more than half (a plurality is not enough).

def held_counties(conn, cid):
    """[(county_location_id, count_title_id)] of the Count titles `cid` holds directly."""
    return [(r[1], r[0]) for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
              "(l:LocationNode {type: 'County'}) WHERE t.tier = 'Count' RETURN t.id, l.id ORDER BY t.id, l.id",
        {"c": cid})]


def folk_majority(conn, held):
    """The faith MORE THAN HALF of the folk of these counties keep: {faith, faith_name, share, n,
    by_county: {county: the faith that county's own folk hold a strict majority of}} or None.
    `held` is [(county_location_id, count_title_id)]; the counts are faith_policy.folk_tally's."""
    from db import faith_policy as fp
    tally, by_county = {}, {}
    for loc, tid in held:
        t = fp.folk_tally(conn, tid)
        own = fp.strict_majority(t)
        if own:
            by_county[loc] = catalog.resolve_id(own)
        for rid, n in t.items():
            k = catalog.resolve_id(rid)
            tally[k] = tally.get(k, 0) + n
    n = sum(tally.values())
    top = fp.strict_majority(tally)
    if not top or n <= 0:
        return None
    return {"faith": top, "faith_name": _faith_name(top), "share": tally[top] / n, "n": n,
            "by_county": by_county}


def take_people_faith_check(conn, pid):
    """(why_not | None, detail): offered when MORE THAN HALF of the folk of the counties he holds keeps
    a faith other than his (no faith holds a majority: no chip). detail: {faith, faith_name, counties:
    [county ids whose own majority keeps it]}."""
    from db import marriage_player
    ref = marriage_player._regent_guard(conn, pid)
    if ref:
        return ref, {}
    held = held_counties(conn, pid)
    if not held:
        return "you hold no county", {}
    maj = folk_majority(conn, held)
    if not maj or maj["n"] < FOLK_MIN_SAMPLE:
        return "your people are divided in faith", {}
    mine = religion.religion_of(conn, pid)[0]
    if mine and catalog.resolve_id(mine) == maj["faith"]:
        return "your people keep your faith", {}
    counties = [loc for loc, rid in sorted(maj["by_county"].items()) if rid == maj["faith"]]
    return None, {"faith": maj["faith"], "faith_name": maj["faith_name"], "counties": counties}


def take_people_faith(conn, pid, day=None):
    """The player takes his people's faith: the conversion helper on him (follow, piety reset, ban cleared,
    the old faith's ire through reprice, the `converted` deed) and ONE unrest drop (PEOPLE_UNREST_DROP) in
    each county whose folk majority keeps that faith, through the established unrest door
    (castellans._bump_county_unrest on finance_engine's state). -> {ok, faith, faith_name, counties, lines}."""
    why, det = take_people_faith_check(conn, pid)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    from db import religion_mechanics as rm
    got = rm.convert_soul(conn, pid, det["faith"], day=(datetime.date.fromordinal(_day(conn, day))
                                                       if day is not None else None), via="people")
    if not got.get("ok"):
        return {"ok": False, "reason": got.get("reason") or "it could not be done", "lines": []}
    from db import castellans, finance_engine as fe
    titles = dict((loc, tid) for loc, tid in held_counties(conn, pid))
    st = fe._load_state(conn)
    for loc in det["counties"]:
        castellans._bump_county_unrest(conn, st, loc, titles.get(loc, ""), PEOPLE_UNREST_DROP)
    fe._save_state(conn, st)
    got = dict(got)
    got.update(faith_name=det["faith_name"], counties=list(det["counties"]),
               lines=[f"You take the {det['faith_name']} of your people."])
    return got
