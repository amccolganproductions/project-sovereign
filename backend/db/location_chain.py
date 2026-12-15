"""THE ONE LOCATION-CHAIN RESOLVER (on-foot P1.2a, S5.5 pulled forward).

Every "which fort is this?" in the code climbed CONTAINS its own way: six private
`_fort_of_room` copies (bodies, crime_actions, dressing, fight_law, key_deeds, sneak_state)
plus idle_engine.fort_of_room, each Room-only or each a little different, so a soul on the
castle GROUNDS (the Fortification node itself) belonged to no fort in half of them. One climb
now, two readings of it:

  fort_of_location(conn, node)              the Fortification AT OR ABOVE the node (self
                                            included): a keep room, a keep, the bailey itself
  fort_of_location(conn, node, strict=True) the Room-only reading the crime / sneak / dressing
                                            copies always had: a node held by a Structure held
                                            by a Fortification, else None (the grounds node is
                                            NOT a room of the fort there; P3.1 decides that law)

  place_of_location(conn, node)             the outdoor PLACE at or above the node
                                            (Fortification, Settlement or Village)
  drama_forts(conn, node)                   the fort ids a beat staged for a soul standing on
                                            `node` is filed under (EventNode.fort_id): a Room
                                            by its building's place; an outdoor node itself,
                                            plus the castle a town draws (castle_link)

Kuzu law: CONTAINS nests (LOCATED_IN does not); every LIMIT has its ORDER BY. Pure reads.
"""
import json

FORT_TYPES = ("Fortification", "Fort")      # 'Fort': key_deeds' alias, kept so its reading is exact
PLACE_TYPES = ("Fortification", "Settlement", "Village")
_MAX_HOPS = 8


def hamlet_fort_of_blob(blob):
    """Estate Hamlet -> its fort_id from LocationNode.blob, or None. Shared with move_engine.grounds_of."""
    try:
        b = json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
        fid = b.get("fort_id") if isinstance(b, dict) else None
        return str(fid) if fid else None
    except Exception:
        return None


def hamlet_fort(conn, node_id):
    """The Fortification an estate Hamlet belongs to (blob.fort_id), or None."""
    if not node_id or conn is None:
        return None
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": str(node_id)})
    return hamlet_fort_of_blob(row[0]) if row else None


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _loc_tree(conn):
    if conn is None:
        return None
    from db import pass_memo
    if not pass_memo.is_active():
        return None
    from db import word
    return word.loc_tree(conn)


def _chain(conn, node_id, max_hops=_MAX_HOPS):
    """[(id, type)] from the node up its CONTAINS line, self first."""
    tree = _loc_tree(conn) if node_id else None
    if tree is not None:
        parents_of, _, type_of = tree
        out, cur = [], str(node_id)
        for _hop in range(max_hops):
            if not cur or cur not in type_of: break
            out.append((cur, type_of[cur]))
            ps = parents_of.get(cur)
            cur = ps[0] if ps else None
        return out
    out, cur = [], node_id
    for _hop in range(max_hops):
        if not cur:
            break
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": str(cur)})
        if row is None:
            break
        out.append((str(cur), row[0] or ""))
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": str(cur)})
        cur = up[0] if up else None
    return out


def fort_of_location(conn, node_id, strict=False):
    """The Fortification a node belongs to, or None (see the module note). The two-hop read is
    the fast path for a keep room (one query, as every copy paid before)."""
    if not node_id or conn is None:
        return None
    try:
        tree = _loc_tree(conn)
        if tree is not None:
            parents_of, _, type_of = tree
            fs = [f for b in parents_of.get(str(node_id), ()) if type_of.get(b) == "Structure"
                  for f in parents_of.get(b, ()) if type_of.get(f) == "Fortification"]
            if fs:
                return min(fs)
        else:
            row = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)"
                             "-[:CONTAINS]->(r:LocationNode {id: $rid}) "
                             "WHERE f.type = 'Fortification' AND b.type = 'Structure' "
                             "RETURN f.id ORDER BY f.id LIMIT 1", {"rid": str(node_id)})
            if row and row[0]:
                return str(row[0])
        if strict:
            return None
        for nid, typ in _chain(conn, node_id):
            if typ in FORT_TYPES:
                return nid
            if typ == "Hamlet":
                fid = hamlet_fort(conn, nid)
                if fid:
                    return fid
    except Exception as exc:
        print(f"[location] fort of {node_id} unread: {exc}")
    return None


def place_of_location(conn, node_id):
    """The outdoor place (Fortification, Settlement, Village, or an estate Hamlet's
    fort_id) at or above the node, or None (the wild, a county inn, a road)."""
    if not node_id or conn is None:
        return None
    try:
        for nid, typ in _chain(conn, node_id):
            if typ in PLACE_TYPES:
                return nid
            if typ == "Hamlet":
                return hamlet_fort(conn, nid) or nid
    except Exception as exc:
        print(f"[location] place of {node_id} unread: {exc}")
    return None


def one_ground(place_a, place_b):
    """Two outdoor PLACES one walk apart: the same place, or a town and the castle it draws
    (move_engine.castle_embedded). Anything else is a journey."""
    if not place_a or not place_b:
        return False
    if place_a == place_b:
        return True
    try:
        import move_engine
        return bool(move_engine.castle_embedded([place_a], [place_b]))
    except Exception:
        return False


def with_each_other(conn, node_a, node_b):
    """Do two souls standing on these nodes stand in one place (one_ground of their places)?"""
    return one_ground(place_of_location(conn, node_a), place_of_location(conn, node_b))


def drama_forts(conn, node_id):
    """The fort ids (EventNode.fort_id) under which a beat for a soul standing on `node_id` was
    staged: the castle pump files under the fort, the town's pump (idle_engine.pump_town /
    town_welcome) under the settlement. A Room answers its building's place; an outdoor node
    answers itself, then the castle a town draws (or the town a castle sits in). Ordered, no
    duplicates; [] when the node is nowhere."""
    if not node_id or conn is None:
        return []
    out = []
    place = place_of_location(conn, node_id)
    if place:
        out.append(place)
    try:
        import move_engine
        link = move_engine.castle_link(place) if place else None
        if link:
            for k in ("fort_id", "town_id"):
                if link.get(k) and link[k] not in out:
                    out.append(link[k])
    except Exception as exc:
        print(f"[location] castle link of {node_id} unread: {exc}")
    return out


TRAVEL_SINGLETONS = frozenset({
    "loc_travel_camp_room", "loc_travel_camp",
    "loc_travel_column_room", "loc_travel_column",
    "loc_travel_deck_room", "loc_travel_deck",
})


def _polygon_rings(poly):
    out = []

    def walk(p):
        if not isinstance(p, list) or not p:
            return
        if (isinstance(p[0], (list, tuple)) and len(p[0]) >= 2
                and all(isinstance(v, (int, float)) for v in p[0][:2])):
            out.append(p)
        else:
            for q in p:
                walk(q)

    walk(poly)
    return out


def _point_in_rings(px, py, rings):
    inside = False
    for ring in rings:
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i][0], ring[i][1]
            x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            if ((y1 > py) != (y2 > py)
                    and px < (x2 - x1) * (py - y1) / ((y2 - y1) or 1e-12) + x1):
                inside = not inside
    return inside


def _county_at_xy(conn, x, y):
    res = conn.execute(
        "MATCH (c:LocationNode) WHERE c.type = 'County' "
        "RETURN c.id, c.polygon ORDER BY c.id")
    while res.has_next():
        cid, raw = res.get_next()
        if not cid or not raw:
            continue
        try:
            poly = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            continue
        if _point_in_rings(float(x), float(y), _polygon_rings(poly)):
            return str(cid)
    return ""


def _active_player_journey(conn):
    """The player's live v2 journey via travel_api._player_journey() when
    tick_engine holds this conn, else GameState.journeys read from `conn`."""
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            import travel_api
            return travel_api._player_journey()
    except Exception:
        pass
    row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    if not row or not row[0]:
        return None
    try:
        rows = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    for j in rows or ():
        if isinstance(j, dict) and j.get("v") == 2 and j.get("is_player"):
            return j
    return None


def _county_of_chain(conn, node_id):
    for nid, typ in _chain(conn, node_id):
        if typ == "County":
            return nid
        if typ == "Hamlet":
            fid = hamlet_fort(conn, nid)
            if fid:
                for cnid, ctyp in _chain(conn, fid):
                    if ctyp == "County":
                        return cnid
    return ""


def county_of_location(conn, node_id):
    """The County `node_id`'s CONTAINS chain reaches, or '' (on-foot G#6(2)).
    For a travel singleton (camp / column / deck), resolves the player's
    active journey's current county from its halt or path position; never
    guesses when no journey is active."""
    if not node_id or conn is None:
        return ""
    try:
        hit = _county_of_chain(conn, node_id)
        if hit:
            return hit
        if str(node_id) not in TRAVEL_SINGLETONS:
            return ""
        j = _active_player_journey(conn)
        if not j:
            return ""
        pe = j.get("pending_event") or {}
        if isinstance(pe, dict):
            pe_c = (pe.get("data") or {}).get("county") or pe.get("county")
            if pe_c:
                return str(pe_c)
        from db import journey_runtime as jr
        pt = None
        if j.get("state") == "at_stop":
            stop = jr.current_stop(j)
            if stop.get("county"):
                return str(stop["county"])
            if stop.get("poi_id"):
                stop_c = _county_of_chain(conn, stop["poi_id"])
                if stop_c:
                    return stop_c
            if stop.get("x") is not None and stop.get("y") is not None:
                pt = (float(stop["x"]), float(stop["y"]))
        if pt is None and j.get("path"):
            from position_model import road_point_at
            pt = road_point_at(j["path"], jr.party_frac(j))
        if pt is not None:
            by_xy = _county_at_xy(conn, pt[0], pt[1])
            if by_xy:
                return by_xy
        leg = jr._leg_at(j)
        if leg and leg.get("county"):
            return str(leg["county"])
        if j.get("county"):
            return str(j["county"])
        leg_counties = j.get("leg_counties") or []
        if leg_counties:
            idx = max(0, min(len(leg_counties) - 1, int(j.get("leg_index", 0) or 0)))
            entry = leg_counties[idx]
            if isinstance(entry, (list, tuple)):
                for c in entry:
                    if c:
                        return str(c)
            elif entry:
                return str(entry)
        if leg and leg.get("edges"):
            for edge in leg.get("edges") or ():
                for nid in (edge if isinstance(edge, (list, tuple)) else (edge,)):
                    if nid:
                        ec = _county_of_chain(conn, nid)
                        if ec:
                            return ec
        for key in ("from", "to"):
            if j.get(key):
                ec = _county_of_chain(conn, j[key])
                if ec:
                    return ec
    except Exception as exc:
        print(f"[location] county of {node_id} unread: {exc}")
    return ""
