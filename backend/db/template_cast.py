"""WHO A SHIPPED TUTORIAL WORLD PRE-BAKES (user, 2026-11-21).

A tutorial template (backend/tutorials/<id>) is copied into a fresh world each
game. The user wants it to carry far more written sheets and painted faces than
a normal world, so a player's PC writes and paints less: "loads of the portraits
done, more so than normal, plus sheets for characters".

A normal world writes and paints on INTENT (memory: enrich on intent, not
proximity): the inner circle at succession_prep, everyone else as they are met.
This list is only for the template builder - it runs when the backend is started
with SOVEREIGN_TEMPLATE_PREBAKE=1 (logs/claudeapi/prewrite_template.ps1 style),
never in play. Writing ahead changes nothing a player can see: a written soul is
never rewritten on meeting (is_placeholder gates every writer) and a painted face
is reused on meeting (file existence is the portrait cache). Faces stay hidden
until met: world_api.character_portrait serves only portrait_engine.face_known.

In priority order (the cap keeps the most useful first):
  1. everyone under the lord's seat castle roof (roster.fort_roster, deep);
  2. the rulers of his circle (ruler_circle.circles: border, liege, vassal, kin,
     de jure grievance), then each one's council and close kin;
  3. the seat town's notables (reeves.town_notables: head, inn and tavern
     keepers, shop keepers, first families).
NOT the town's ordinary folk (user 11-21: "do we need 320?" - 10-31's templates
carried ~40-60 a world; ~70-120 of the people met early is the aim).
The living only. Returns a list of cids, without the player.
"""

CAP = 120


def _ids(conn, q, params):
    out = []
    try:
        r = conn.execute(q, params)
        while r.has_next():
            v = r.get_next()[0]
            if v:
                out.append(v)
    except Exception as exc:
        print(f"[template_cast] read skipped: {exc}")
    return out


def _castle(conn, pid):
    from db import lieges, roster
    from db.finance_engine import _seat_fort
    tid = lieges.top_title(conn, pid)
    fort = _seat_fort(conn, tid) if tid else None
    if not fort:
        return []
    try:
        return [row["id"] for row in roster.fort_roster(conn, fort, deep=True, exclude_player=True)]
    except Exception as exc:
        print(f"[template_cast] castle roster skipped: {exc}")
        return []


def _circle(conn, pid):
    from db import ruler_circle
    try:
        pairs = ruler_circle.circles(ruler_circle._picture(conn))
    except Exception as exc:
        print(f"[template_cast] ruler circle skipped: {exc}")
        return []
    rulers = sorted({b for (a, b) in pairs if a == pid})
    out = list(rulers)
    for r in rulers:
        out += _ids(conn, "MATCH (x:Character) WHERE x.council_of = $r RETURN x.id", {"r": r})
        out += _ids(conn, "MATCH (r:Character {id: $r})-[:MARRIED_TO]-(x:Character) RETURN x.id", {"r": r})
        out += _ids(conn, "MATCH (r:Character {id: $r})-[:IS_PARENT_OF]-(x:Character) RETURN x.id", {"r": r})
    return out


def _notables(conn, pid):
    """The seat town's people a newcomer seeks first: reeve, inn and tavern
    keepers, the priest, guild masters, every shop's keeper (reeves.town_notables)."""
    from db import reeves
    sid = reeves.seat_settlement(conn, pid)
    if not sid:
        return []
    try:
        rows = reeves.town_notables(conn, sid, limit=120)
    except Exception as exc:
        print(f"[template_cast] town notables skipped: {exc}")
        return []
    out = []
    for row in rows or []:
        cid = row.get("id") if isinstance(row, dict) else (row[0] if row else None)
        if cid:
            out.append(cid)
    return out


def select(conn, pid, cap=CAP):
    """The template's wider cast, most useful first, living, deduplicated.
    Not the seat town's ordinary folk: it holds hundreds (485 in the 11-21
    Tutoria), and the user wanted ~60-100 a world, the people met early."""
    ordered, seen = [], {pid}
    for group in (_castle, _circle, _notables):
        for cid in group(conn, pid):
            if cid not in seen:
                seen.add(cid)
                ordered.append(cid)
    if not ordered:
        return []
    alive = set(_ids(conn,
                     "MATCH (x:Character) WHERE x.id IN $ids "
                     "AND coalesce(x.is_dead, false) = false RETURN x.id",
                     {"ids": ordered}))
    out = [c for c in ordered if c in alive][:cap]
    print(f"[template_cast] {len(out)} soul(s) to pre-bake (of {len(ordered)} found, cap {cap})")
    return out
