"""The fort-household walk, once.

Travel musters, tick passes and drama casting each hand-rolled the same
Fortification→Structure→Character query with DIFFERENT filters — so a dead
resident could ride out with a travelling party (no is_dead filter in
travel/tick) yet never be cast in a drama. fort_roster is the one walk;
consumers say what they need through flags.

include_dead defaults to False everywhere — the unification is a deliberate
bug-fix: the dead stay out of parties, tick moves and castings alike.
"""

def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def fort_tree_ids(conn, fort_id):
    """The fort node, its Structures, and their Rooms — every LOCATED_IN
    anchor that counts as 'under the fort's roof'. (Two explicit hops, not
    CONTAINS*0..2 — Kuzu's zero-hop case is unreliable.)"""
    ids = {fort_id}
    structures = []
    for sid, stype in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
            "RETURN s.id, s.type", {"fid": fort_id}):
        ids.add(sid)
        if stype == "Structure":
            structures.append(sid)
    for sid in structures:
        for rid, rtype in _rows(
                conn,
                "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) "
                "RETURN r.id, r.type", {"sid": sid}):
            if rtype == "Room":
                ids.add(rid)
    return ids


def fort_roster(conn, fort_id, *, include_dead=False, exclude_player=False,
                with_beds=False, with_casting=False, deep=False):
    """Everyone housed under the fort's roof, as dicts.

    Base keys: id, name, roles, is_placeholder. with_beds adds bed
    (SLEEPS_AT room id); with_casting adds gender, dob, visible_traits,
    hidden_traits, secret_faith (and implies with_beds). deep walks the
    full fort tree (fort node + Structures + Rooms — travel's muster wants
    souls anchored anywhere under the roof, not just at Structures)."""
    with_beds = with_beds or with_casting
    opt = ""
    cols = "c.id, c.name, c.roles, coalesce(c.is_placeholder, false)"
    if with_beds:
        opt += "OPTIONAL MATCH (c)-[:SLEEPS_AT]->(bed:LocationNode) "
        cols += ", bed.id"
    if with_casting:
        opt += "OPTIONAL MATCH (c)-[:SECRETLY_FOLLOWS]->(sr:ReligionNode) "
        cols += (", c.gender, c.dob, c.visible_traits, c.hidden_traits, "
                 "sr.id")
    dead = "" if include_dead else " AND coalesce(c.is_dead, false) = false"

    if deep:
        ids = list(fort_tree_ids(conn, fort_id))
        rows = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            f"WHERE l.id IN $ids{dead} {opt}RETURN {cols}",
            {"ids": ids})
    else:
        rows = _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            f"WHERE b.type = 'Structure'{dead} {opt}RETURN {cols}",
            {"fid": fort_id})

    out = []
    for row in rows:
        rec = {"id": row[0], "name": row[1], "roles": row[2] or [],
               "is_placeholder": bool(row[3])}
        i = 4
        if with_beds:
            rec["bed"] = row[i]
            i += 1
        if with_casting:
            rec["gender"], rec["dob"] = row[i], row[i + 1]
            rec["visible_traits"] = row[i + 2]
            rec["hidden_traits"] = row[i + 3]
            rec["secret_faith"] = row[i + 4]
        if exclude_player and "Player" in rec["roles"]:
            continue
        out.append(rec)
    return out
