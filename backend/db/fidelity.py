"""fidelity.py - YOUR BONDS: a soul's marriage and affairs, told where a betrayal is decided.

User, 2026-11-08 (Ymma, wed to Orm, took the lord to bed with nothing in her prompt
tying the offer to her marriage). There is NO loyalty stat: fidelity is READ from what
the world already holds, at the moment it matters -
  * the bonds: living spouses (MARRIED_TO) and lovers (IS_LOVER), minus the one asking;
  * her heart toward each, in words (OPINION_OF, ATTRACTION_TO via feel_words);
  * the law: adultery is a crime only where the county's faith keeps a church court
    (deeds.county_law - the same reader the deed records use), and only when a
    marriage is in it.
Her traits, vows and faith (already in her prompt) decide what she does with it.

Three readers: the offer block (someone reaches for her with a kiss or more), her parley
turn while someone she desires is in the room (so it covers HER courting too), and the
idle seek_intimacy choice. Wording: dialogue_dynamic_prompts DYN_BOND* / DYN_BONDS*.
Never raises: any failure returns "" (a missing line, never a broken turn).
"""

# Offers that put a bond at stake (user 11-08: a kiss counts).
BOND_VERBS = frozenset({"kiss", "lie_beside", "be_intimate", "lie_together", "lie_with"})

# The desire that makes the bonds worth telling during a talk: feel_words' "interested".
TEMPTED_AT = 20


def _rows(conn, q, p):
    res = conn.execute(q, p)
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _score(conn, table, a, b):
    rows = _rows(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
                       "RETURN r.score", {"a": a, "b": b})
    return int(rows[0][0] or 0) if rows else 0


def bonds_of(conn, cid, exclude=()):
    """[(id, name, 'spouse'|'lover')] - living, minus `exclude`; a spouse who is
    also a lover is told once, as a spouse."""
    ex = set(exclude or ())
    out, seen = [], set()
    for kind, q in (
            ("spouse", "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
                       "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id, s.name"),
            ("lover", "MATCH (c:Character {id: $id})-[:IS_LOVER]-(s:Character) "
                      "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id, s.name")):
        for sid, name in sorted(_rows(conn, q, {"id": cid})):
            if sid in ex or sid in seen or sid == cid:
                continue
            seen.add(sid)
            out.append((sid, name or "someone", kind))
    return out


def _county_strict(conn, cid, place_id=None):
    from db import deeds
    if not place_id:
        rows = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                           "RETURN l.id", {"id": cid})
        place_id = rows[0][0] if rows else ""
    return deeds.county_law(conn, deeds.county_of_place(conn, place_id))[1]


def _join(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _bond_phrases(conn, cid, bonds):
    import dialogue_dynamic_prompts as ddp
    from db.feel_words import approx_opinion, approx_attraction
    out = []
    for sid, name, kind in bonds:
        feel = ddp.fill(ddp.DYN_BOND_FEEL,
                        opinion=approx_opinion(_score(conn, "OPINION_OF", cid, sid)),
                        attraction=approx_attraction(_score(conn, "ATTRACTION_TO", cid, sid)))
        tmpl = ddp.DYN_BOND_SPOUSE if kind == "spouse" else ddp.DYN_BOND_LOVER
        out.append(ddp.fill(tmpl, name=name, feel=feel))
    return out


def _law(conn, cid, wed, place_id):
    import dialogue_dynamic_prompts as ddp
    if not wed:
        return ""
    return " " + (ddp.DYN_BONDS_LAW_CHURCH if _county_strict(conn, cid, place_id)
                  else ddp.DYN_BONDS_LAW_NONE)


def offer_line(conn, cid, actor_cid, actor_name, verb, place_id=None):
    """The line under SOMEONE REACHES FOR YOU when the offer puts a bond at stake:
    hers (she is wed or has a lover other than the one asking) and/or the asker's
    (he is wed to someone other than her). "" otherwise."""
    try:
        import dialogue_dynamic_prompts as ddp
        if (verb or "").lower() not in BOND_VERBS:
            return ""
        # one's own spouse asking is a lawful bed, co-wives and all (deeds: "a co-wife
        # ... is a lawful bed, not adultery"): no betrayal to tell
        if actor_cid and any(b[0] == actor_cid and b[2] == "spouse" for b in bonds_of(conn, cid)):
            return ""
        mine = bonds_of(conn, cid, exclude=(actor_cid,))
        theirs = [b for b in bonds_of(conn, actor_cid, exclude=(cid,))
                  if b[2] == "spouse"] if actor_cid else []
        if not mine and not theirs:
            return ""
        wed = any(b[2] == "spouse" for b in mine) or bool(theirs)
        law = _law(conn, cid, wed, place_id)
        actor = actor_name or "they"
        if mine:
            who = _join(b[1] for b in mine)
            line = ddp.fill(ddp.DYN_BONDS_OFFER, bonds="; ".join(_bond_phrases(conn, cid, mine)),
                            who=who)
            if theirs:
                line += " " + ddp.fill(ddp.DYN_BONDS_ACTOR_WED, actor=actor,
                                       names=_join(b[1] for b in theirs))
            return line + law
        return ddp.fill(ddp.DYN_BONDS_THEIRS, actor=actor,
                        names=_join(b[1] for b in theirs)) + law
    except Exception as exc:
        print(f"[fidelity] offer line skipped: {exc}")
        return ""


def tempted_line(conn, cid, present, place_id=None):
    """The bonds line for a parley turn: shown only while someone she DESIRES
    (attraction >= TEMPTED_AT) who is not one of her bonds and not a child is in
    the room. `present`: [{'id', 'age'?}]. "" otherwise."""
    try:
        from db.ages import ROMANCE_MIN
        bonds = bonds_of(conn, cid)
        if not bonds:
            return ""
        bond_ids = {b[0] for b in bonds}
        tempted = False
        for c in present or ():
            oid = c.get("id")
            age = c.get("age")
            if not oid or oid == cid or oid in bond_ids:
                continue
            if isinstance(age, int) and age < ROMANCE_MIN:
                continue
            if _score(conn, "ATTRACTION_TO", cid, oid) >= TEMPTED_AT:
                tempted = True
                break
        if not tempted:
            return ""
        return talk_line(conn, cid, bonds, place_id)
    except Exception as exc:
        print(f"[fidelity] tempted line skipped: {exc}")
        return ""


def talk_line(conn, cid, bonds=None, place_id=None):
    """The bonds line without a trigger (idle seek_intimacy): "" with no bonds."""
    try:
        import dialogue_dynamic_prompts as ddp
        bonds = bonds_of(conn, cid) if bonds is None else bonds
        if not bonds:
            return ""
        wed = any(b[2] == "spouse" for b in bonds)
        return (ddp.fill(ddp.DYN_BONDS_TALK, bonds="; ".join(_bond_phrases(conn, cid, bonds)),
                         who=_join(b[1] for b in bonds))
                + _law(conn, cid, wed, place_id))
    except Exception as exc:
        print(f"[fidelity] talk line skipped: {exc}")
        return ""
