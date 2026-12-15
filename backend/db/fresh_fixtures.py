"""Shared probe fixtures: mint what a PLAYED world has and a fresh one lacks.

A freshly generated keep is an empty shell: its people are LOCATED_IN the
Fortification and it has no Structure or Rooms until somebody first approaches
(main._materialize_fort_interior, the lazy path of /api/world/poi).  A probe
that needs rooms, doors or a gaol must build the interior on its world copy
the way the game does, not assume an earlier visit.  Idempotent.
"""


def materialize_fort(conn, fort_id):
    """Build the keep's Structure + Rooms and home its household, exactly as
    the game does on first entry (ensure_poi_structures + assign_castle_rooms).
    No-op when the fort already has rooms.  Returns True if anything is built."""
    if not fort_id:
        return False
    res = conn.execute(
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(:LocationNode {type: 'Structure'})"
        "-[:CONTAINS]->(:LocationNode {type: 'Room'}) RETURN count(*)",
        {"id": fort_id})
    if res.has_next() and res.get_next()[0] > 0:
        return False
    from db.generate_on_demand import ensure_poi_structures
    from db.castle_household_assign import assign_castle_rooms
    structs = ensure_poi_structures(conn, fort_id)
    for s in structs or []:
        assign_castle_rooms(conn, s.get("id"))
    return True


def materialize_player_fort(conn):
    """materialize_fort for the player's own fort; returns its id (or None)."""
    from db.household_generator import _fort_around
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    if not res.has_next():
        return None
    fort = _fort_around(conn, res.get_next()[0])
    materialize_fort(conn, fort)
    return fort


def _fort_has_role(conn, fort_id, role):
    res = conn.execute(
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(:LocationNode {type: 'Structure'})"
        "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.blob",
        {"id": fort_id})
    import json
    while res.has_next():
        try:
            if (json.loads(res.get_next()[0] or "{}") or {}).get("room_role") == role:
                return True
        except (TypeError, ValueError):
            continue
    return False


def materialize_fort_with_role(conn, role, limit=12):
    """Build keep interiors, the player's first and then the rest in id order,
    until one holds a room of `role` (e.g. 'gaol': a round hall-and-tower keep is
    built without one, so the player's own may not).  At most `limit` builds.
    Returns that fort's id, or None."""
    first = materialize_player_fort(conn)
    order = [first] if first else []
    res = conn.execute("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                       "RETURN f.id ORDER BY f.id")
    while res.has_next():
        fid = res.get_next()[0]
        if fid not in order:
            order.append(fid)
    built = 0
    for fid in order:
        if _fort_has_role(conn, fid, role):
            return fid
        if built >= limit:
            break
        if materialize_fort(conn, fid):
            built += 1
            if _fort_has_role(conn, fid, role):
                return fid
    return None
