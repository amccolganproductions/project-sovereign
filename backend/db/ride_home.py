"""A soul of the lord's travelling company rides home alone from a town.

When the lord arrives in a town with companions, knights or guards, their
LOCATED_IN anchor moves to the town and GameState.last_trip records them as his
company. If he later rides on without one of them, she takes the road back to
her own home (her SLEEPS_AT bed's castle, town or village) as an independent
one-rider journey of kind KIND ('home_ride' — deliberately not an 'npc_'
prefix so noble_travel neither counts her against its concurrent noble-trip
cap nor stages roadside meetings for her), or settles straight into her house
and bed when the road is an hour or less or cannot be routed.

Callers wired to this module:
  * travel_api's set-out (travel_api.travel_set_out / _send_left_behind_home)
    for a soul of the lord's company he leaves behind when setting out from a
    town or village.
  * the lord's "Go home" command chip (main._deed_chips offers it through
    can_order_home; parley_turn carries it out on her accept through
    order_home_accepted).
  * tick_engine's arrival dispatch (tick_engine._advance_journeys) when a
    journey of kind 'home_ride' reaches its destination after
    journey_runtime.arrive_party has placed her on the bare destination node.
"""

from db import drama_engine
from db import guests
from db import noble_travel
from db import schedule_model
from db.journey_runtime import (
    _place_above,
    company_at_liberty,
    drop_from_last_trip,
    home_anchor_at,
)


KIND = "home_ride"


def _one(conn, query, params=None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _bed_of(conn, cid):
    if not cid:
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"id": cid},
    )
    return row[0] if row else None


def _anchor_of(conn, cid):
    if not cid:
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    return row[0] if row else None


def home_place_of(conn, cid):
    """The id of the castle, town or village above `cid`'s SLEEPS_AT bed
    (_place_above), or '' when she has no bed."""
    bed = _bed_of(conn, cid)
    if bed:
        return _place_above(conn, bed) or ""
    # (review 2026-11-10) No bed (several systems take a SLEEPS_AT away when
    # they move a soul): her home_id, if it names a place. Only as a fallback:
    # home_id alone is not a reliable home (a hired castle servant keeps her
    # old town house there), which is why the bed is asked first.
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
               {"id": cid}) if cid else None
    home_id = (row[0] or "") if row else ""
    return (_place_above(conn, home_id) or "") if home_id else ""


def can_send_home(conn, cid):
    """(ok: bool, why: str) whether `cid` can be sent home: alive; not the
    player; at liberty; not already on a journey; has a home place; and the
    place above her LOCATED_IN anchor is a different place from her home
    place."""
    if not cid:
        return False, "no_character"
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_dead, false), c.roles",
        {"id": cid},
    )
    if not row:
        return False, "unknown_character"
    is_dead, roles = bool(row[0]), list(row[1] or [])
    if "Player" in roles:
        return False, "is_player"
    if is_dead:
        return False, "dead"
    if cid not in company_at_liberty(conn, [cid]):
        return False, "not_at_liberty"
    if schedule_model._journey_of(conn, cid) is not None:
        return False, "already_on_journey"
    home_place = home_place_of(conn, cid)
    if not home_place:
        return False, "no_home_place"
    anchor = _anchor_of(conn, cid)
    here_place = _place_above(conn, anchor) if anchor else None
    if not here_place:
        return False, "no_current_place"
    if here_place == home_place:
        return False, "already_home"
    return True, ""


def settle_home(conn, cid, place_id):
    """Place `cid` at home in `place_id`: her LOCATED_IN anchor on
    home_anchor_at(conn, cid, place_id) (or `place_id` itself when that is
    None) and her LIVE position in her bed's room when she has one in that
    place, else on the anchor; written via move_engine.place_npc. Returns the
    node she was placed in. Idempotent."""
    import move_engine
    import tick_engine

    if move_engine._conn is None:
        move_engine._conn = conn
    if move_engine._get_locations is None and tick_engine._get_locations is not None:
        move_engine._get_locations = tick_engine._get_locations

    anchor = home_anchor_at(conn, cid, place_id) or place_id
    place = _place_above(conn, place_id) or place_id
    bed = _bed_of(conn, cid)
    if bed and _place_above(conn, bed) == place:
        target = bed
    else:
        target = anchor
    move_engine.place_npc(cid, target, anchor_id=anchor)
    return target


def send_home(conn, cid, why=""):
    """Send `cid` from the place she currently stands in to her home place.
    Returns {"ok": bool, "mode": "ride" | "at_once" | "", "to": str,
    "reason": str}."""
    ok, reason = can_send_home(conn, cid)
    if not ok:
        return {"ok": False, "mode": "", "to": "", "reason": reason}

    import tick_engine

    if tick_engine._conn is None:
        tick_engine._conn = conn
    guests._ensure_noble_travel(conn)

    home_place = home_place_of(conn, cid)
    anchor = _anchor_of(conn, cid)
    here_place = _place_above(conn, anchor) if anchor else None

    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    name = (crow[0] if crow and crow[0] else None) or "A companion"
    tier = noble_travel._tier_of(cid)
    now_min = drama_engine.now_abs(conn)
    trip_id = f"home|{cid}|{now_min}"

    row = None
    try:
        row = noble_travel._build_trip(
            cid,
            name,
            tier,
            here_place,
            home_place,
            KIND,
            trip_id,
            {"leader": cid, "companions": [], "guards": []},
            None,
        )
    except Exception as exc:
        print(f"[ride home] road for {cid} not built: {exc}")
        row = None

    # Her tail on the lord ends here (review 2026-11-10): the three-day tail
    # tick_engine._arrival_company arms on his company in a town outlived her
    # going home and would have walked her after him from her own keep.
    try:
        from db import idle_engine
        _n_rh = idle_engine._note(cid)
        if (_n_rh.get("follow") or None) is not None \
                or (_n_rh.get("town_tail") or None) is not None:
            # no note: a note here is written into her own plan as her words;
            # what happened is her caller's memory to write (travel_api).
            # A tail PARKED while she sat at a tavern (town_tail) ends too
            # (FIXES-1 F1.4): _end_follow drops it.
            idle_engine._end_follow(conn, cid, now_min)
        _n_rh.pop("town_tail", None)
        _n_rh.pop("town_tail_goto", None)
        idle_engine._note(cid).pop("goto", None)
    except Exception as exc:
        print(f"[ride home] tail of {cid} not ended: {exc}")

    if row is not None:
        row["public"] = False
        tick_engine.register_journey(row)
        noble_travel._pop_live_locs([cid])
        mode = "ride"
    else:
        settle_home(conn, cid, home_place)
        mode = "at_once"

    drop_from_last_trip(conn, [cid])
    # HER BARS ARE BANKED AS SHE GOES (review 2026-11-11): the town pump banks a live soul who
    # is not in the place, but only when it next pulses - and a lord who Waits or sleeps first
    # would leave her bars running down the road, no pass feeding or bedding her, to meet the
    # midnight health and stress charge. Banking is idempotent (a dark soul is left as she is);
    # her place in the castle pump's league set is forgotten so that pump switches her on again
    # when she is home and in its league (a soul it still believed in would stay dark).
    try:
        from db import needs as _needs_rh
        _needs_rh.deactivate(conn, cid, now_min)
    except Exception as exc:
        print(f"[ride home] bars of {cid} not banked: {exc}")
    try:
        from db import idle_engine as _ie_rh
        _ie_rh._league_prev.discard(cid)
    except Exception:
        pass
    why_suffix = f" ({why})" if why else ""
    print(f"[ride home] {cid} {here_place} -> {home_place} [{mode}]{why_suffix}")
    return {"ok": True, "mode": mode, "to": home_place, "reason": why}


def can_order_home(conn, player_id, cid):
    """(ok, why) whether the lord's "Go home" order may be put to `cid`:
    can_send_home's own answer, and the lord is not on the road himself (a
    knight riding in his column is on no journey of his own, so
    can_send_home alone would let him be sent off from the saddle)."""
    if player_id and schedule_model._journey_of(conn, player_id) is not None:
        return False, "lord_on_road"
    # ONLY HIS OWN COMPANY, AND ONLY AWAY FROM HIS OWN ROOF (review 2026-11-10).
    # can_send_home alone asks "is she away from her home place?", and with no bed
    # that home falls back to home_id: a hired castle servant keeps her old town
    # house there, so at the lord's own keep she was offered "Go home" and would
    # have ridden to a house she left years ago; in a town any soul of the talk
    # with a home elsewhere was offered it too. The order is for the souls who
    # rode out with him (last_trip, the one store of his company), while he is
    # where that ride took him and that is not his own home.
    from db.journey_runtime import last_trip_company
    to, cids = last_trip_company(conn)
    if not to or cid not in cids:
        return False, "not_in_company"
    lord_home = home_place_of(conn, player_id) if player_id else ""
    if lord_home and (_place_above(conn, to) or to) == lord_home:
        return False, "already_home"
    return can_send_home(conn, cid)


def order_home_accepted(conn, cid):
    """She accepted the lord's "Go home" order (the talk's order_response):
    she takes the road home now (send_home). Writes no memory: the talk is
    her memory of being sent, and the left-behind memory (travel_api) is
    never written for her, since send_home drops her from his company.
    Returns send_home's dict; ok False (the state changed during the talk,
    or she has already gone) changes nothing and is logged. Never raises."""
    try:
        res = send_home(conn, cid, why="sent home by the lord")
    except Exception as exc:
        print(f"[ride home] go-home order for {cid} failed: {exc}")
        return {"ok": False, "mode": "", "to": "", "reason": "error"}
    if not res.get("ok"):
        print(f"[ride home] go-home order for {cid} not carried out: "
              f"{res.get('reason')}")
    return res


def on_arrival(conn, j):
    """Arrival hook for a journey row of kind KIND after arrive_party has run:
    settles the rider into her home Structure anchor and bed room. Never
    raises."""
    try:
        if not isinstance(j, dict) or j.get("kind") != KIND:
            return
        cid = j.get("char_id")
        dest = j.get("to")
        if not cid or not dest:
            return
        settle_home(conn, cid, dest)
    except Exception as exc:
        print(f"[ride home] arrival settle skipped: {exc}")
