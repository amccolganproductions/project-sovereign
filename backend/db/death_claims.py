"""Succession claims for secret lover's children (Epic A, The Heir — A5d).

A secret lover's child (IS_PARENT_OF.is_secret_lover_child) is not in the line of
succession, but gains a CLAIM_ON edge on the titles held by the deceased parent —
a pretender in waiting.

Post-commit entry point:
    secret_child_claims(conn, dead_cid, successions, at_minute) -> int
"""

CLAIM_YEARS = 10  # matching war_engine.CLAIM_YEARS: a passed-over heir nurses it this long


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def secret_child_claims(conn, dead_cid, successions, at_minute) -> int:
    """Create succession claims for all living secret lover's children of a deceased title holder.

    For each living secret lover's child of `dead_cid`, and for each title passed in
    `successions` not now held by that child, creates a CLAIM_ON edge with
    kind='succession', since_day, and expires_day matching war_engine.on_succession.

    Idempotent: crash replays or existing succession claims will not duplicate edges.
    Returns the count of claims created.
    """
    if not conn or not dead_cid or not successions:
        return 0

    from db import death_engine, paternity

    day_ord = int((at_minute or 0) // 1440)
    expires_day = int(day_ord + CLAIM_YEARS * 365)
    claims_made = 0

    try:
        # Living children of the deceased parent (legal or sired)
        kids_by_id = {
            cid: cname
            for cid, cname in _rows(
                conn,
                "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN DISTINCT c.id, c.name ORDER BY c.id",
                {"p": dead_cid},
            )
            if cid
        }
        if paternity._has_table(conn, "SIRED"):
            for cid, cname in _rows(
                conn,
                "MATCH (p:Character {id: $p})-[:SIRED]->(c:Character) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN DISTINCT c.id, c.name ORDER BY c.id",
                {"p": dead_cid},
            ):
                if cid:
                    kids_by_id.setdefault(cid, cname)
        kids = [(cid, kids_by_id[cid]) for cid in sorted(kids_by_id)]
        if not kids:
            return 0

        # A child the dead man SIRED is a pretender while its truth is little
        # known - legitimate cuckoo or bastard alike (paternity.is_secret_child).
        # A child on his IS_PARENT_OF line is one only in the legacy shape
        # (is_secret_lover_child): never his own cuckoo, who simply inherits.
        sired_ids = set()
        if paternity._has_table(conn, "SIRED"):
            sired_ids = {r[0] for r in _rows(
                conn, "MATCH (p:Character {id: $p})-[:SIRED]->(c:Character) "
                      "RETURN c.id", {"p": dead_cid})}
        secret_kids = [
            (cid, cname) for cid, cname in kids
            if (paternity.is_secret_child(conn, cid) if cid in sired_ids
                else death_engine.is_secret_lover_child(conn, cid))
        ]
        if not secret_kids:
            return 0

        for child_id, child_name in secret_kids:
            for s in successions:
                if not isinstance(s, dict):
                    continue
                tid = s.get("title_id")
                if not tid:
                    continue

                # Not now held by that child
                if s.get("successor_id") == child_id:
                    continue
                if _one(
                    conn,
                    "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                    "RETURN t.id ORDER BY t.id LIMIT 1",
                    {"c": child_id, "t": tid},
                ):
                    continue

                # Check-before-create on kind = 'succession'
                if _one(
                    conn,
                    "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
                    "WHERE cl.kind = 'succession' "
                    "RETURN cl.kind ORDER BY cl.kind LIMIT 1",
                    {"c": child_id, "t": tid},
                ):
                    continue

                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:CLAIM_ON {kind: 'succession', "
                    "since_day: $d, expires_day: $e}]->(t)",
                    {"c": child_id, "t": tid, "d": day_ord, "e": expires_day},
                )
                claims_made += 1
                disp = child_name or child_id
                print(f"[claims] {disp} gained succession claim on {tid}")
    except Exception as exc:
        print(f"[claims] secret child claims skipped: {exc}")

    return claims_made
