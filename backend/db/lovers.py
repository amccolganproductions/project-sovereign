"""Lovers and break-ups: server actions on typed deeds (2026-10-06).

Prose never changes the world; the end-of-scene reckoning no longer mints
lovers or handles break-ups. An accepted intimacy deed (be_intimate or
lie_together) makes the pair lovers under the married/concubine and minor rules.
"""
import types


def _has_edge(conn, table, a, b):
    """Does a `table` edge stand between these two, in EITHER direction?
    Two DIRECTED matches, Kuzu law compliant."""
    try:
        for x, y in ((a, b), (b, a)):
            res = conn.execute(
                f"MATCH (p:Character {{id: $a}})-[r:{table}]->"
                f"(q:Character {{id: $b}}) RETURN count(r)",
                {"a": x, "b": y})
            if res.has_next() and (res.get_next()[0] or 0) > 0:
                return True
    except Exception:
        pass
    return False


def _edge_score(conn, table, from_id, to_id):
    """Return the score on an edge, or 0 if missing/unreadable."""
    try:
        res = conn.execute(
            f"MATCH (a:Character {{id: $from_id}})-[r:{table}]->(b:Character {{id: $to_id}}) "
            f"RETURN r.score",
            {"from_id": from_id, "to_id": to_id})
        if res.has_next():
            row = res.get_next()
            if row and row[0] is not None:
                return int(row[0])
    except Exception:
        pass
    return 0


def _char_info(conn, cid):
    """Return (gender, sexuality) for a character."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.gender, c.sexuality",
            {"id": cid})
        if res.has_next():
            row = res.get_next()
            return (row[0] or "", row[1] or "")
    except Exception:
        pass
    return ("", "")


def is_sexuality_compatible(char_a, char_b):
    """Would A seek B at all? One direction only.
    Faithful reimplementation of population_engine.is_sexuality_compatible:
    does not import population_engine (avoiding scipy cold import overhead)."""
    sx = (getattr(char_a, "sexuality", "") or "")
    if sx.startswith("Asexual"):
        return False
    gender_a = getattr(char_a, "gender", "") or ""
    gender_b = getattr(char_b, "gender", "") or ""
    if sx == "Heterosexual" and gender_a == gender_b:
        return False
    if sx == "Homosexual" and gender_a != gender_b:
        return False
    return True


def openly_bound(conn, a, b):
    """True if MARRIED_TO or CONCUBINE_OF stands between a and b in EITHER direction.
    CONCUBINE_OF is a LAZY table (may not exist): guard its query in try/except."""
    if not conn or not a or not b or a == b:
        return False
    if _has_edge(conn, "MARRIED_TO", a, b):
        return True
    try:
        if _has_edge(conn, "CONCUBINE_OF", a, b):
            return True
    except Exception:
        pass
    return False


def on_intimacy(conn, a, b, now_min, bed=False):
    """Called when an intimacy deed (be_intimate or lie_together) is accepted.
    Returns True if they became lovers now.

    ONE NIGHT (deed reactions P3, the user's design of 2026-10-21): two who
    hold no lover tie and are NOT openly bound do not become lovers on the
    act any more. A BED (`bed`, lie_together) opens the one-night matter -
    each side answers "another night" or "once was enough", and only both
    yes makes them lovers (db/contracts.py on_bed); an intimate embrace
    makes nothing. A married or concubine pair is unchanged below."""
    if not conn or not a or not b or a == b:
        return False

    # Already lovers (IS_LOVER either direction): return False, change nothing.
    if _has_edge(conn, "IS_LOVER", a, b):
        return False

    # REFUSE (return False) if either is under 16 or the minor fence bars romance
    from db import contact_engine, bond_rules
    if contact_engine.romance_barred(conn, a, b):
        return False

    ages = contact_engine.ages_of(conn, (a, b))
    age_a = ages.get(a)
    age_b = ages.get(b)
    if age_a is None or age_b is None:
        return False
    if age_a < bond_rules.LOVER_MIN_AGE or age_b < bond_rules.LOVER_MIN_AGE:
        return False

    # If openly_bound(a, b): they become lovers ONLY if bond_rules.npc_lover_pair_ok
    # holds on their LIVE values AND sexuality is compatible both ways.
    if openly_bound(conn, a, b):
        attr_a_b = _edge_score(conn, "ATTRACTION_TO", a, b)
        attr_b_a = _edge_score(conn, "ATTRACTION_TO", b, a)
        op_a_b = _edge_score(conn, "OPINION_OF", a, b)
        op_b_a = _edge_score(conn, "OPINION_OF", b, a)

        gender_a, sx_a = _char_info(conn, a)
        gender_b, sx_b = _char_info(conn, b)

        char_a = types.SimpleNamespace(id=a, age=age_a, gender=gender_a, sexuality=sx_a)
        char_b = types.SimpleNamespace(id=b, age=age_b, gender=gender_b, sexuality=sx_b)

        if not bond_rules.npc_lover_pair_ok(char_a, char_b, attr_a_b, attr_b_a, op_a_b, op_b_a):
            return False
        if not (is_sexuality_compatible(char_a, char_b) and is_sexuality_compatible(char_b, char_a)):
            return False
    else:
        if bed:
            try:
                from db import contracts
                contracts.on_bed(conn, a, b, minute=now_min)
            except Exception as exc:
                print(f"[lovers] one-night matter skipped: {exc}")
        return False
    return bind(conn, a, b)


def bind(conn, a, b):
    """Make two souls lovers: IS_RIVAL deleted directed both ways, IS_LOVER
    merged both ways. The one writer of a live lover tie (on_intimacy for a
    bound pair; the one-night matter's both-yes). -> True when written."""
    if not conn or not a or not b or a == b:
        return False
    # Becoming lovers: delete IS_RIVAL directed both ways; merge IS_LOVER both ways.
    try:
        fresh = not conn.execute(
            "MATCH (x:Character {id: $a})-[:IS_LOVER]-(y:Character {id: $b}) "
            "RETURN 1 LIMIT 1", {"a": a, "b": b}).has_next()
        for _x, _y in ((a, b), (b, a)):
            conn.execute(
                "MATCH (x:Character {id: $x})-[r:IS_RIVAL]->(y:Character {id: $y}) DELETE r",
                {"x": _x, "y": _y})
        conn.execute(
            "MATCH (x:Character {id: $a}), (y:Character {id: $b}) MERGE (x)-[:IS_LOVER]->(y)",
            {"a": a, "b": b})
        conn.execute(
            "MATCH (x:Character {id: $a}), (y:Character {id: $b}) MERGE (x)-[:IS_LOVER]->(y)",
            {"a": b, "b": a})
        print(f"[lovers] {a[:8]} and {b[:8]} are lovers now")
        if fresh:
            # the day they became lovers: a SECRET deed, the pair alone know
            # it (bf1031). Only a NEW tie writes it - an old world's lovers
            # are the doctor's - and bond_begun never writes twice.
            from db import life_deeds
            life_deeds.bond_begun(conn, "lovers_begun", a, b)
        return True
    except Exception as exc:
        print(f"[lovers] on_intimacy failed: {exc}")
        return False


def break_up(conn, a, b, now_min):
    """Returns True if it ended a bond. Only when IS_LOVER stands between them
    (either direction) and they are NOT married (MARRIED_TO either direction)."""
    if not conn or not a or not b or a == b:
        return False

    if not _has_edge(conn, "IS_LOVER", a, b):
        return False
    if _has_edge(conn, "MARRIED_TO", a, b):
        return False

    try:
        # Two DIRECTED deletes of IS_LOVER.
        for _x, _y in ((a, b), (b, a)):
            conn.execute(
                "MATCH (x:Character {id: $a})-[r:IS_LOVER]->(y:Character {id: $b}) DELETE r",
                {"a": _x, "b": _y})
        # MERGE IS_RIVAL both directions.
        for _x, _y in ((a, b), (b, a)):
            conn.execute(
                "MATCH (x:Character {id: $a}), (y:Character {id: $b}) MERGE (x)-[:IS_RIVAL]->(y)",
                {"a": _x, "b": _y})
        print(f"[lovers] {a[:8]} and {b[:8]} broke it off")
        # Past as Deeds D3 (R10): the affair's open parent deed closes
        # (ongoing false, end_minute set) and `affair_ended` is minted - the
        # one closer, life_deeds.close_affair. After the edges are cut, in no
        # transaction.
        try:
            from db import life_deeds
            life_deeds.close_affair(conn, a, b, now_min, mint=True)
        except Exception as exc:
            print(f"[lovers] affair close skipped: {exc}")
        return True
    except Exception as exc:
        print(f"[lovers] break_up failed: {exc}")
        return False
