"""Sleep-until-morning bed resolution & movement (bug 162849)."""
import json


def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _morning_wake(conn):
    """Seasonal morning wake time mirroring game/src/core/sun.ts wakeHours().morning."""
    import world_clock as wc
    d, _ = wc.now(conn)
    raw = max(wc.rising(d), wc.sun_times(d)["sunrise"]) + 60
    wm = (round(raw / 5) * 5) % 1440
    h, m = wm // 60, wm % 60
    return wm, h, f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _ancestry(conn, loc_id, max_hops=8):
    if not loc_id:
        return []
    cur = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type", {"id": str(loc_id)})
    chain, seen = [], set()
    while cur and cur[0] not in seen and len(chain) < max_hops:
        seen.add(cur[0])
        chain.append((str(cur[0]), str(cur[1] or ""), str(cur[2] or "")))
        cur = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) "
                         "RETURN p.id, p.name, p.type ORDER BY p.id LIMIT 1", {"id": chain[-1][0]})
    return chain


def _current_room_id(conn, pid, room_id=None):
    if room_id:
        return str(room_id)
    try:
        import mainref
        locs = getattr(mainref.live_main(), "character_locations", None)
        if isinstance(locs, dict) and locs.get(pid):
            return str(locs[pid])
    except Exception:
        pass
    r = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    return str(r[0]) if r and r[0] else None


def _nav_for_room(conn, room_id):
    nav, key_for = {}, {"Room": "room", "Structure": "interior", "Fortification": "poi",
                        "Settlement": "settlement", "Village": "settlement", "County": "county"}
    for lid, _name, ltype in _ancestry(conn, room_id):
        k = key_for.get(ltype)
        if k and k not in nav:
            nav[k] = lid
    return nav


def _guest_chamber_in(conn, fort_id):
    for rid, rname, raw in _rows(
        conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
              "WHERE s.type = 'Structure' AND r.type = 'Room' RETURN r.id, r.name, coalesce(r.blob, '') ORDER BY r.id",
        {"f": fort_id},
    ):
        try: b = json.loads(raw) if raw else {}
        except Exception: b = {}
        if str(b.get("room_role") or "").lower() == "guest_chamber" or "guest" in str(b.get("plan_key") or "").lower():
            return str(rid), str(rname or "Guest Chamber")
    return None, None


def sleep_bed_status(conn, pid, room_id=None):
    """Check whether the player can sleep until morning right now and locate their bed."""
    wm, wh, wl = _morning_wake(conn)
    res = lambda ok, rid=None, rname=None, reason=None: {
        "ok": ok, "room_id": rid, "room_name": rname,
        "wake_minute": wm, "wake_hour": wh, "wake_label": wl, "reason": reason,
    }
    if not pid:
        return res(False, reason="No player character found.")
    from db import fight as fight_mod, lodging, post_engine, span_engine, visits
    if span_engine._is_lord_dead(conn, pid):
        return res(False, reason="You are no longer among the living.")
    d, t = span_engine._clock(conn)
    col = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.collapsed_until, 0)", {"c": pid})
    if col and int(col[0] or 0) > d.toordinal() * 1440 + t:
        return res(False, reason="You have collapsed and cannot retire to bed.")
    if fight_mod.current(conn):
        return res(False, reason="You cannot sleep while a fight is under way.")
    formal = span_engine._in_formal_session()
    if formal in ("moot", "council"):
        return res(False, reason=f"The {formal} is sitting.")
    if span_engine._in_active_parley(conn, pid):
        return res(False, reason="Finish your parley before retiring for the night.")
    if span_engine._on_road_journey(conn, pid):
        return res(False, reason="You are on the road — make camp from the travel bar instead.")
    if span_engine._in_war_field_scene(conn):
        return res(False, reason="The field holds you.")
    here_id = _current_room_id(conn, pid, room_id)
    here_ids = {x[0] for x in _ancestry(conn, here_id)} if here_id else set()
    if not here_ids:
        return res(False, reason="No bed of yours is at hand.")
    # 1. Rented inn room (refuse inside an unrented inn)
    venue = lodging.room_context(conn, pid, here_id).get("venue")
    if venue:
        yours = venue.get("yours") or []
        return (res(True, str(yours[0]["id"]), str(yours[0]["name"] or "your room")) if yours
                else res(False, reason="Take a room first — the house does not let its beds to a guest who has not paid for them."))
    # 2. Home keep / home residence via SLEEPS_AT
    bed_rid = post_engine._bed_of(conn, pid)
    bed_chain = _ancestry(conn, bed_rid) if bed_rid else []
    if bed_chain:
        anchor = next((x[0] for x in bed_chain if x[2] == "Fortification"), None) or \
                 next((x[0] for x in bed_chain if x[2] == "Structure"), None)
        if bed_rid in here_ids or (anchor and anchor in here_ids):
            return res(True, str(bed_rid), bed_chain[0][1] or "your bedchamber")
    # 3. Assigned guest chamber while hosted at another lord's keep
    try:
        for v in visits.live_for(conn, pid):
            hf = str(v.get("host_fort") or "")
            if v.get("guest") == pid and v.get("state") in ("staying", "leaving") and hf in here_ids:
                gid, gname = _guest_chamber_in(conn, hf)
                if gid:
                    return res(True, gid, gname)
    except Exception:
        pass
    return res(False, reason="No bed of yours is at hand — take a room at an inn or return to your keep.")


def resolve_and_move_to_bed(conn, pid, room_id=None):
    """Validate via sleep_bed_status, place the player in their bedchamber, and return nav."""
    st = sleep_bed_status(conn, pid, room_id=room_id)
    if not st["ok"]:
        return {**st, "nav": None}
    target, moved = st["room_id"], False
    try:
        import move_engine as me
        if me._conn is conn:
            me.place_player(target, clear_pose=True, reason="sleep-bed")
            moved = True
    except Exception as exc:
        print(f"[sleep_bed] place_player fallback: {exc}")
    if not moved:
        cur = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
        if not cur or str(cur[0]) != target:
            conn.execute("MATCH (c:Character {id: $p})-[loc:LOCATED_IN]->(:LocationNode) DELETE loc", {"p": pid})
            conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)", {"p": pid, "r": target})
        try:
            import mainref
            locs = getattr(mainref.live_main(), "character_locations", None)
            if isinstance(locs, dict):
                locs[pid] = target
        except Exception:
            pass
    return {**st, "nav": _nav_for_room(conn, target)}
