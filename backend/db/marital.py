"""The dossier's Marital status row (the-span plan item 8, user 2026-10-14).

marital_of(conn, cid) reads the edges that already define it and returns
    {"status": "married"|"betrothed"|"widowed"|"unwed"|"concubine",
     "to": <other soul's id or None>, "more": <int, only when > 0>}
or None for the dead. The GATE (who may see it) and the NAME fog live with the
caller (player_api.character_dossier), which holds the family-tree gate.

Precedence, one status per soul:
  married    any MARRIED_TO edge. A widow who remarried is MARRIED, not widowed.
             Several wives (polygamous faiths, religion epic M7): `to` is the
             EARLIEST wedding (wed date, then id -- never insertion order, which
             differs per world) and `more` counts the rest.
  betrothed  a BETROTHED_TO edge (either direction).
  concubine  (cid)-[:CONCUBINE_OF]->(patron); `to` is the patron. A concubine
             who is also the lord's lover is a concubine: the concubinage is
             public, the bond is not. IS_LOVER is NEVER read here (secret).
  widowed    (cid)-[:WIDOW_OF]->(late spouse). Directed: the dead husband is
             not "widowed" by his own widow's edge.
  unwed      everything else, FORMER_SPOUSE_OF included (a divorce is not a
             widowhood and not a marriage).
WIDOW_OF / CONCUBINE_OF / BETROTHED_TO are LAZY tables: each read is guarded on
its own so a world that never booted loses that one rule, not the row.
"""


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _try(conn, q, p):
    try:
        return _rows(conn, q, p)
    except Exception:
        return []


def marital_of(conn, cid):
    if not cid:
        return None
    p = {"id": cid}
    dead = _try(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.is_dead, false)", p)
    if dead and dead[0][0]:
        return None
    # `wed` is a late column on MARRIED_TO; fall back to id order without it.
    wives = _try(conn, "MATCH (c:Character {id: $id})-[r:MARRIED_TO]-(s:Character) "
                       "RETURN DISTINCT s.id, r.wed ORDER BY r.wed, s.id", p)
    if not wives:
        wives = _try(conn, "MATCH (c:Character {id: $id})-[:MARRIED_TO]-"
                           "(s:Character) RETURN DISTINCT s.id ORDER BY s.id", p)
    if wives:
        out = {"status": "married", "to": wives[0][0]}
        if len({w[0] for w in wives}) > 1:
            out["more"] = len({w[0] for w in wives}) - 1
        return out
    bt = _try(conn, "MATCH (c:Character {id: $id})-[:BETROTHED_TO]-(s:Character) "
                    "RETURN DISTINCT s.id ORDER BY s.id", p)
    if bt:
        return {"status": "betrothed", "to": bt[0][0]}
    cc = _try(conn, "MATCH (c:Character {id: $id})-[:CONCUBINE_OF]->(s:Character) "
                    "RETURN DISTINCT s.id ORDER BY s.id", p)
    if cc:
        return {"status": "concubine", "to": cc[0][0]}
    wd = _try(conn, "MATCH (c:Character {id: $id})-[:WIDOW_OF]->(s:Character) "
                    "RETURN DISTINCT s.id ORDER BY s.id", p)
    if wd:
        return {"status": "widowed", "to": None}
    return {"status": "unwed", "to": None}
