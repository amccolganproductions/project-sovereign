"""The arrival snapshot — who stands where under a roof (movement W3).

Extracted from /api/room's household-materialization block so ENTERING a
structure can seed it synchronously (move_engine's structure-crossing
hook): the client's first roster read finds everyone at their posts
instead of an empty hall that trickles full on the idle drip (the "room
looks empty, people pop in" complaint).

Dict-only writes — ZERO Kuzu writes, no stall risk. Ordering matters:
callers run this AFTER any schedule pass, because the castle-bubble pass
re-homes staff into their plan rooms and would silently undo earlier
seeding (the same lesson as the outdoor seeding in move_engine).

Two modes:
  full=False — /api/room's self-heal, exactly as before: the castle pass
      fires only when unseeded placeholders or unplaced named staff exist,
      so it never fights the idle engine's fine-grained walks.
  full=True — the ARRIVAL snapshot (enter a structure): the pass runs
      unconditionally; everyone the schedule owes this roof stands at
      their post before the first roster read. Safe because _castle_pass
      itself skips parley members, journey riders, seekers/followers,
      honors drama overrides — and (W3) never the player.
"""
import zlib


def _char_name(conn, cid):
    try:
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
        if r.has_next():
            return r.get_next()[0] or cid
    except Exception:
        pass
    return cid


def _is_hand_role(roles):
    """True when `roles` names a trade apprentice or hand (placeholder_generator:
    `f"{role}'s Apprentice"` / `f"{role}'s Hand"`)."""
    for x in (roles or ()):
        s = str(x).strip().lower()
        if s in ("apprentice", "hand") or s.endswith(("'s apprentice", "'s hand")):
            return True
    return False


def _shop_master_cid(conn, struct_id, anchored_roles, player_id=None):
    """The structure's living master by occupation role, copying trade_engine._master_of
    (`title in {str(x).strip().lower() for x in (roles or [])}`, living souls only,
    lowest cid first). None when no soul carries an occupation master role."""
    from db.placeholder_generator import OCCUPATIONS
    subcat = ""
    sname = ""
    try:
        r = conn.execute("MATCH (s:LocationNode {id: $sid}) RETURN s.name, s.blob",
                         {"sid": struct_id})
        if r.has_next():
            sname, raw = r.get_next()
            if raw:
                import json
                b = json.loads(raw)
                if isinstance(b, dict):
                    subcat = b.get("charter_subcategory") or ""
    except Exception:
        pass
    if not subcat and sname:
        nl = sname.lower()
        for key in OCCUPATIONS:
            if key.lower() in nl:
                subcat = key
                break
    if subcat:
        titles = {OCCUPATIONS.get(subcat, ("Keeper", 1))[0].lower()}
    else:
        titles = {v[0].strip().lower() for v in OCCUPATIONS.values() if v}

    dead = set()
    if anchored_roles:
        try:
            dr = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_dead, false) = true RETURN c.id",
                {"ids": sorted(anchored_roles)})
            while dr.has_next():
                dead.add(dr.get_next()[0])
        except Exception:
            pass

    for cid in sorted(anchored_roles):
        if cid in dead:
            continue
        roles = {str(x).strip().lower() for x in (anchored_roles[cid] or [])}
        if roles & titles:
            return cid

    for q in (
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(rm:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(rm:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "RETURN c.id, c.roles ORDER BY c.id",
    ):
        try:
            r = conn.execute(q, {"id": struct_id})
            while r.has_next():
                cid, raw_roles = r.get_next()
                if cid == player_id:
                    continue
                roles = {str(x).strip().lower() for x in (raw_roles or [])}
                if roles & titles:
                    return cid
            break
        except Exception:
            continue
    return None


def _house_room_for(cid, hour, day_key, rooms_meta, bed_room, hand=False):
    """Deterministic house placement: night -> their bed; day -> the shop room
    (`shop_room` on a planned shop) or common room (hall-role, else a
    ground-floor room), with a stable per-day ~25% chance of keeping to their
    own room. Replaces the old random dispersal, whose lottery could empty the
    very room the player walked into. Houses have no drama-reconstruction
    contract (castle pools are fort-only), so determinism here is free. Night
    is the household's for the DATE (room lighting epic), at the hour
    granularity the castle day keeps.

    `hand` (a town shop's, P8 2026-11-14: an Apprentice or Hand, not the
    master): by day at the trade's WORK ROOM (the room whose blob says
    `work_room`, town_shop_plan), while the master keeps the `shop_room`
    without taking the 1-in-4 bedroom retreat during open hours (which would
    leave the counter unmanned a quarter of days). A house with no work room
    is unchanged."""
    import world_clock
    if world_clock.household_night_hour(day_key, hour) and bed_room:
        return bed_room
    shop = None
    common = None
    ground = None
    work = None
    has_work = False
    for rid, z, blob in rooms_meta:
        if blob:
            if shop is None and '"shop_room": true' in blob:
                shop = rid
            if common is None and '"room_role": "hall"' in blob:
                common = rid
            if '"work_room": true' in blob:
                has_work = True
                if work is None and hand:
                    work = rid
        if ground is None and (z or 0) == 0:
            ground = rid
    target = work or shop or common or ground or (rooms_meta[0][0] if rooms_meta else None)
    if bed_room and not (has_work and not hand) and (zlib.crc32(f"{cid}|{day_key}".encode()) % 4) == 0:
        return bed_room
    return target or bed_room


def _placed_elsewhere(conn, struct_id, cids, locations):
    """The ones of `cids` (written residents of this house, standing OUTSIDE its rooms) whose
    schedule puts them elsewhere right now AND who are standing there: in the street, or in
    the building their day names (her faith's house of worship at the office hour, the hall).
    Walking into a townsman's house at 09:15 on a Sunday must not yank him out of church
    (WP-H review). ONE bulk context for all of them, one parent read and one rooms read; no
    per-soul query. A soul whose schedule says this house, or who cannot be read, is not here."""
    cand = [c for c in cids if locations.get(c)]
    if not cand:
        return set()
    try:
        res = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
            "WHERE p.type IN ['Settlement', 'Village', 'Hamlet'] RETURN p.id ORDER BY p.id",
            {"sid": struct_id})
        town = res.get_next()[0] if res.has_next() else None
        if not town:
            return set()
        from db import street_crowd
        from db.schedule_model import resolve_schedule
        ctx = street_crowd.street_ctx(conn, town, cand)
        where = {}
        for cid in cand:
            try:
                node = (resolve_schedule(conn, cid, ctx=ctx) or {}).get("node") or {}
            except Exception:
                continue
            if node.get("id") and node["id"] != struct_id:
                where[cid] = node
        rooms_of = {}
        want = sorted({n["id"] for n in where.values() if n.get("type") == "Structure"})
        if want:
            r = conn.execute(
                "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                "WHERE s.id IN $ids AND r.type = 'Room' RETURN s.id, r.id", {"ids": want})
            while r.has_next():
                sid, rid = r.get_next()
                rooms_of.setdefault(sid, set()).add(rid)
        out = set()
        for cid, node in where.items():
            live = locations.get(cid)
            if node.get("type") == "Structure":
                if live == node["id"] or live in rooms_of.get(node["id"], ()):
                    out.add(cid)
            elif live == node["id"]:
                out.add(cid)          # the street (the settlement node)
        return out
    except Exception as exc:
        print(f"[seed] who stands elsewhere unread: {exc}")
        return set()


def _seat_the_faithful(conn, struct_id, locations, *, player_id, parley_members, c_date, c_min):
    """The structure being seeded IS a town house of worship at the hour of an office: the
    written residents whose schedule names it for the holy office stand in its entrance room
    (door law respected), so walking into the church after a load finds them there with the
    priest (WP-H review). Returns how many were placed. One bulk context, no per-soul query."""
    from db import holy_day
    if c_date is None or not holy_day.office_on_now(c_date, int(c_min or 0) % 1440):
        return 0
    from db import religion
    row = conn.execute("MATCH (s:LocationNode {id: $sid}) RETURN s.blob", {"sid": struct_id})
    blob = row.get_next()[0] if row.has_next() else None
    try:
        import json
        sub = (json.loads(blob) if blob else {}).get("charter_subcategory")
    except (TypeError, ValueError):
        sub = None
    if sub not in religion.RELIGIOUS_SUBCATS:
        return 0
    res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
        "WHERE p.type IN ['Settlement', 'Village'] RETURN p.id ORDER BY p.id", {"sid": struct_id})
    town = res.get_next()[0] if res.has_next() else None
    if not town:
        return 0
    cids = []
    r = conn.execute(
        "MATCH (p:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false RETURN DISTINCT c.id ORDER BY c.id", {"t": town})
    skip = set(parley_members or ()) | {player_id}
    while r.has_next():
        cid = r.get_next()[0]
        if cid not in skip:
            cids.append(cid)
    if not cids:
        return 0
    import move_engine
    room = move_engine.entrance_room_of(struct_id)
    if not room:
        return 0
    from db import door_locks
    from db import drama_engine
    from db import street_crowd
    from db.schedule_model import resolve_schedule
    ctx = street_crowd.street_ctx(conn, town, cids)
    now_min = drama_engine.now_abs(conn)
    placed = 0
    for cid in cids:
        if locations.get(cid) == room:
            continue
        try:
            sc = resolve_schedule(conn, cid, ctx=ctx) or {}
        except Exception:
            continue
        if sc.get("activity") != holy_day.ACT_OFFICE or (sc.get("node") or {}).get("id") != struct_id:
            continue
        try:
            if door_locks.sealed_against(conn, cid, room, now_min, locations):
                continue
        except Exception as exc:
            print(f"[seed] sealed check skipped for {cid}: {exc}")
        locations[cid] = room
        placed += 1
    return placed


def _apply_workplace_commuters(conn, struct_id, structure_rooms, locations,
                               anchored, anchored_roles, placeholder_ids,
                               unplaced_named, beds_wanted, *,
                               player_id, parley_members, away_out):
    """Align non-fort structure presence with WORKS_AT commuter schedules."""
    try:
        from db import workplace as _wp
    except ImportError:
        return
    parley, rooms_set, anchored_set = set(parley_members or ()), set(structure_rooms), set(anchored)
    res_wp = (_wp.bulk_workplaces(conn, anchored) or {}) if anchored else {}
    away_cands = [c for c in anchored if res_wp.get(c) and res_wp[c] != struct_id and c not in parley]
    wp_workers = [w for w in (_wp.workers_at(conn, struct_id) or [])
                  if w.get("id") and w["id"] != player_id
                  and w["id"] not in away_out and w["id"] not in anchored_set]
    if not away_cands and not wp_workers:
        return
    ctx = None
    try:
        tr = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
            "WHERE p.type IN ['Settlement', 'Village', 'Hamlet'] RETURN p.id ORDER BY p.id",
            {"sid": struct_id})
        town = tr.get_next()[0] if tr.has_next() else None
        if town:
            from db import street_crowd
            ctx = street_crowd.street_ctx(conn, town, away_cands + [w["id"] for w in wp_workers])
    except Exception:
        pass
    from db.schedule_model import resolve_schedule
    walking, _ie_wp = set(), None
    try:
        from db import idle_engine as _ie_wp
        walking = _ie_wp.walking_cids()
    except Exception:
        pass

    def _sched_nid(cid, roles):
        try:
            return ((resolve_schedule(conn, cid, roles=roles, ctx=ctx) or {}).get("node") or {}).get("id")
        except Exception:
            return None

    def _clear(cid):
        if locations.get(cid) in rooms_set and cid not in walking and _ie_wp is not None:
            try:
                _ie_wp._pop_room(conn, locations, cid)
            except Exception:
                pass

    out_at_work = set()
    for cid in away_cands:
        nid = _sched_nid(cid, anchored_roles.get(cid))
        if nid and nid != struct_id and nid not in rooms_set:
            out_at_work.add(cid)
            _clear(cid)
    if out_at_work:
        for lst in (placeholder_ids, unplaced_named, beds_wanted):
            lst[:] = [c for c in lst if c not in out_at_work]
    now_min, _dl_wp = 0, None
    if wp_workers:
        try:
            from db import door_locks as _dl_wp, drama_engine as _de_wp
            now_min = int(_de_wp.now_abs(conn) or 0)
        except Exception:
            _dl_wp = None
    for w in wp_workers:
        cid = w["id"]
        if cid in parley or cid in walking:
            continue
        if _sched_nid(cid, w.get("roles")) == struct_id:
            if _dl_wp is not None and locations.get(cid) not in rooms_set:
                try:
                    if ((structure_rooms and all(_dl_wp.sealed_against(conn, cid, r, now_min, locations) for r in structure_rooms))
                            or (locations.get(cid) and _dl_wp.shut_in(conn, cid, locations[cid], now_min, locations))):
                        continue
                except Exception:
                    pass
            anchored.append(cid)
            anchored_roles[cid] = w.get("roles") or ()
            if w.get("is_placeholder"):
                placeholder_ids.append(cid)
            if locations.get(cid) not in rooms_set:
                beds_wanted.append(cid)
        else:
            _clear(cid)


def seed_structure_presence(conn, struct_id, locations, *, player_id,
                            parley_members=(), full=False):
    """Seed the structure's household into its rooms (locations dict only).

    Returns {"fort_id", "structure_rooms", "placeholder_ids", "moved"} —
    /api/room's masked-presences builder consumes the first three."""

    rooms_res = conn.execute(
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.z_level, r.blob",
        {"sid": struct_id})
    rooms_meta = []
    while rooms_res.has_next():
        row = rooms_res.get_next()
        rooms_meta.append((row[0], row[1], row[2]))
    rooms_meta.sort(key=lambda r: (r[1] or 0, r[0]))
    structure_rooms = [r[0] for r in rooms_meta] or [struct_id]

    # Is this structure inside a fort? Castle placement must go through
    # the schedule oracle — random dispersal would contradict the drama
    # engine's account of who was where.
    fort_res = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
        "WHERE p.type = 'Fortification' RETURN p.id", {"sid": struct_id})
    fort_id = fort_res.get_next()[0] if fort_res.has_next() else None

    clock_res = conn.execute(
        "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    c_date, c_min = (clock_res.get_next() if clock_res.has_next()
                     else (None, 480))
    hour = ((c_min or 480) // 60) % 24
    day_key = str(c_date)


    # The story's holds apply BEFORE the roster builds: staged beat
    # participants, prisoners, the bedridden are where the engine swears
    # they are — even between ticks. NEVER the player: he is the TARGET of
    # willed arrivals, and a beat staged where a seeker BELIEVES he is
    # must not yank him there (idle v2.1 — seekers can be wrong).
    live_ov = None
    if fort_id:
        try:
            from db import drama_engine
            from db import door_locks
            now_min = drama_engine.now_abs(conn)
            live_ov = drama_engine.live_overrides(conn, fort_id)
            for ov_cid, ov_room in live_ov.items():
                if ov_room and ov_cid != player_id:
                    # Settle: sealed check (walk-only epic Part A)
                    try:
                        _sealed = door_locks.sealed_against(
                            conn, ov_cid, ov_room, now_min, locations)
                    except Exception as exc:
                        print(f"[seed] sealed check skipped for {ov_cid}: {exc}")
                        _sealed = False
                    if _sealed:
                        cname = _char_name(conn, ov_cid)
                        print(f"[seed] {cname} kept out of {ov_room}: sealed")
                    else:
                        locations[ov_cid] = ov_room
        except Exception as exc:
            print(f"[seed] drama staging skipped: {exc}")

    # Everyone anchored under this roof.
    placeholders = conn.execute(
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid}) "
        "RETURN c.id, c.is_placeholder, c.roles", {"sid": struct_id})
    placeholder_ids = []
    anchored = []
    anchored_roles = {}
    unplaced_named = []
    beds_wanted = []
    # A servant on her HALF-DAY is anchored here but is down at her kin's (db/outings.py): never
    # seeded, never swept into the hall or her bed as a straggler, and if the map still shows
    # her in this roof's rooms (a save mid-half, a stale tick) she is taken off it - unless she
    # is mid-talk with the lord or already walking out on her own feet.
    away_out = set()
    if fort_id:
        try:
            from db import outings
            away_out = outings.away_now_cids(conn, fort_id, overrides=live_ov)
        except Exception as exc:
            print(f"[seed] half-day outings skipped: {exc}")
    while placeholders.has_next():
        row_p = placeholders.get_next()
        cid, is_ph, c_roles = row_p[0], row_p[1], row_p[2]
        if cid == player_id:
            continue  # the player's feet are move_engine's alone
        if cid in away_out:
            if locations.get(cid) in structure_rooms and cid not in (parley_members or ()):
                try:
                    from db import idle_engine as _ie_seed
                    if cid not in _ie_seed.walking_cids():
                        _ie_seed._pop_room(conn, locations, cid)
                except Exception:
                    pass
            continue
        anchored.append(cid)
        anchored_roles[cid] = c_roles or ()
        if is_ph:
            placeholder_ids.append(cid)
        elif locations.get(cid) not in structure_rooms:
            if fort_id:
                unplaced_named.append(cid)  # oracle places them below
            else:
                beds_wanted.append(cid)     # houses: deterministic pass

    # A TOWNSMAN AT HIS OWN DAY ELSEWHERE IS LEFT THERE (WP-H review): a written resident of this
    # house who stands outside it where her schedule puts her now (her faith's house of worship
    # at the office hour, the street) is not pulled back in by the player walking through the
    # door. Houses only (a fort places by its own oracle below); one bulk context.
    if not fort_id and beds_wanted:
        _away = _placed_elsewhere(conn, struct_id, beds_wanted, locations)
        if _away:
            beds_wanted = [c for c in beds_wanted if c not in _away]
    if not fort_id:
        _apply_workplace_commuters(
            conn, struct_id, structure_rooms, locations,
            anchored, anchored_roles, placeholder_ids, unplaced_named, beds_wanted,
            player_id=player_id, parley_members=parley_members, away_out=away_out)

    # Placeholders are PRESENCE, not sheets: nobody gets enriched by being
    # seen. Seed any unplaced staff by their schedule (castle bubbles) or
    # their bed.
    unseeded = [cid for cid in placeholder_ids if cid not in locations or locations.get(cid) == struct_id]
    moved = 0
    if fort_id and (full or unseeded or unplaced_named):
        try:
            import random as rand_mod
            from tick_engine import _castle_pass
            moved = _castle_pass(
                fort_id, hour, day_key,
                locations, set(parley_members or []),
                [], rand_mod.Random(0))
        except Exception as exc:
            print(f"[seed] castle pass skipped: {exc}")

    # Bed maps for whoever still needs a place (one query, not one each).
    # A soul the castle pass stood on the GROUNDS (the fort node — an
    # outdoor post) is placed, not a straggler; re-funneling them indoors
    # would pack the hall with the yard's guards all over again.
    # Only a FORT has grounds: under no fort (a landmark in open country, a
    # county inn) fort_id is None, and `None != None` dropped every unplaced
    # soul — the fisher stayed unseen in his own shack until a clock pass.
    stragglers = [cid for cid in dict.fromkeys(unseeded + unplaced_named + beds_wanted)
                  if locations.get(cid) not in structure_rooms
                  and (fort_id is None or locations.get(cid) != fort_id)]
    beds = {}
    if stragglers:
        bed_res = conn.execute(
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
            "WHERE c.id IN $ids RETURN c.id, r.id", {"ids": stragglers})
        while bed_res.has_next():
            cid, rid = bed_res.get_next()
            beds.setdefault(cid, rid)
    # Same law as the castle pass: no waking room holds more than ROOM_CAP
    # souls. At night a straggler's own bed is always theirs; by day a
    # full room diverts them to their quarters (if there is space) or the
    # next room with any.
    # A babe in arms is skipped by the castle pass (tick_engine._castle_pass),
    # so she always lands here as a straggler — and _house_room_for would post
    # her to the Great Hall by day, alone, away from her mother and her cradle.
    # She goes where her mother stands, or failing that to her own bed (which
    # sleep_assign now copies from her mother, so that is her cradle's room).
    from tick_engine import ROOM_CAP, fort_room_cap
    import world_clock
    night = world_clock.household_night_hour(day_key, hour)

    infant_target = {}
    try:
        from db.sleep_assign import _infants_among
        infant_ids = _infants_among(conn, stragglers)
        mothers = {}
        if infant_ids:
            _ids = sorted(infant_ids)
            for _q in (
                "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) "
                "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id",
                "MATCH (c:Character)-[:IS_CHILD_OF]->(m:Character) "
                "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id",
            ):
                _r = conn.execute(_q, {"ids": _ids})
                while _r.has_next():
                    _c, _m = _r.get_next()
                    mothers.setdefault(_c, _m)
        # Carried babe stays in her carrier's room; otherwise cradle first
        # (bug inbox 11-30), or mother's room as fallback (commoner mothers
        # carry their babe visibly by day in town/village houses).
        _carried_seed = {}
        try:
            from db import infant_care as _ic_ps
            _carried_seed = _ic_ps.all_carried(conn)
        except Exception:
            _ic_ps = None
        for _c in infant_ids:
            _car = _carried_seed.get(_c)
            if _car and locations.get(_car) in structure_rooms:
                infant_target[_c] = locations[_car]
                continue
            _mom = mothers.get(_c)
            _m_loc = locations.get(_mom)
            if (not fort_id and not night
                    and _mom and _m_loc in structure_rooms and _ic_ps is not None
                    and _mom not in _carried_seed.values()):
                _res_pu = _ic_ps.pick_up(conn, _mom, _c, room_id=None)
                if _res_pu.get("ok"):
                    _carried_seed[_c] = _mom
                    infant_target[_c] = _m_loc
                    continue
            if beds.get(_c) in structure_rooms:
                infant_target[_c] = beds[_c]
            elif _m_loc in structure_rooms:
                infant_target[_c] = _m_loc
    except Exception as exc:
        print(f"[seed] infant placement skipped: {exc}")

    # A castle's rooms carry the castle pass's own caps (Long Gallery 8,
    # antechamber 6 - ROLE_CAP); a house keeps the flat ROOM_CAP (L4196).
    caps = {}
    if fort_id:
        for _rid, _z, _b in rooms_meta:
            caps[_rid] = fort_room_cap(None, _rid, fort_id, blob=_b) or ROOM_CAP

    def _cap(rid):
        return caps.get(rid, ROOM_CAP)
    room_counts = {}
    for _loc in locations.values():
        if _loc in structure_rooms:
            room_counts[_loc] = room_counts.get(_loc, 0) + 1
    has_work_room = any(b and '"work_room": true' in b for _r, _z, b in rooms_meta)
    hand_ids = set()
    master_cid = None
    if has_work_room and stragglers:
        hand_ids = {c for c, r in anchored_roles.items() if _is_hand_role(r)}
        master_cid = _shop_master_cid(conn, struct_id, anchored_roles, player_id=player_id)

    for cid in sorted(stragglers):
        if cid in infant_target:
            # Never diverted by ROOM_CAP: a babe goes where she is carried.
            locations[cid] = infant_target[cid]
            room_counts[infant_target[cid]] = room_counts.get(
                infant_target[cid], 0) + 1
            moved += 1
            continue
        if cid in hand_ids:
            is_hand = True
        elif master_cid is not None:
            is_hand = (cid != master_cid)
        elif hand_ids:
            is_hand = False
        else:
            is_hand = (len(anchored) > 1 and cid != min(anchored))
        bed = beds.get(cid) if beds.get(cid) in structure_rooms else None
        target = _house_room_for(cid, hour, day_key, rooms_meta,
                                 bed, hand=is_hand)
        if (target and not (night and target == bed)
                and room_counts.get(target, 0) >= _cap(target)):
            if bed and (night or room_counts.get(bed, 0) < _cap(bed)):
                target = bed
            else:
                spare = [rid for rid, _z, _b in rooms_meta
                         if room_counts.get(rid, 0) < _cap(rid)]
                target = spare[0] if spare else target
        if target:
            # Settle: sealed check (walk-only epic Part A)
            try:
                from db import door_locks
                from db import drama_engine
                now_min = drama_engine.now_abs(conn)
                _sealed = door_locks.sealed_against(
                    conn, cid, target, now_min, locations)
            except Exception as exc:
                print(f"[seed] sealed check skipped for {cid}: {exc}")
                _sealed = False
            if _sealed:
                cname = _char_name(conn, cid)
                print(f"[seed] {cname} kept out of {target}: sealed")
            else:
                locations[cid] = target
                room_counts[target] = room_counts.get(target, 0) + 1
                moved += 1

    # A TOWN'S HOUSE OF WORSHIP at its faith's hour: the written townsfolk whose day is the office
    # stand inside (door law respected). Not in a fort; a failure here seeds nothing and says so.
    if not fort_id:
        try:
            moved += _seat_the_faithful(
                conn, struct_id, locations, player_id=player_id,
                parley_members=parley_members, c_date=c_date, c_min=c_min)
        except Exception as exc:
            print(f"[seed] the faithful not seated: {exc}")
        # A KEEP'S SERVANT ON HER HALF-DAY is at her kin's table: this house is where she is
        # (db/outings.py; placed by the town tick too, but a room entered on a reload or at once
        # on arrival must not wait for one).
        try:
            from db import outings
            moved += outings.seed_visitors(conn, struct_id, locations, parley_members)
        except Exception as exc:
            print(f"[seed] half-day visitors not seated: {exc}")
        # A TOWN'S RITE at its hour (db/town_rites.py): the family and the town stand in the church.
        try:
            from db import town_rites
            moved += town_rites.seed_church(conn, struct_id, locations, parley_members)
        except Exception as exc:
            print(f"[seed] the rite's cast not seated: {exc}")

    # A live non-player soul whose in-memory location sits on this bare
    # Structure node (e.g. a non-resident who walked in from the street while
    # the building was hollow, before its rooms were materialised) is seated in
    # the entrance room so she is visible when the player walks in after her.
    if rooms_meta:
        _on_struct = sorted(
            cid for cid, loc in list(locations.items())
            if loc == struct_id and cid != player_id
            and (cid not in away_out or cid in (parley_members or ())))
        if _on_struct:
            _alive = set()
            try:
                _ares = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "AND coalesce(c.is_dead, false) = false RETURN c.id",
                    {"ids": _on_struct})
                while _ares.has_next():
                    _alive.add(_ares.get_next()[0])
            except Exception as exc:
                print(f"[seed] live-on-structure check skipped: {exc}")
            _entry_room = None
            try:
                from db import idle_engine as _ie_ent
                _entry_room = _ie_ent._structure_entrance(conn, struct_id)
            except Exception:
                _entry_room = None
            if not _entry_room or _entry_room not in structure_rooms:
                _entry_room = min(
                    rooms_meta,
                    key=lambda r: (abs(r[1] or 0), -(r[1] or 0), r[0]))[0]
            _now_ent = None
            try:
                from db import drama_engine as _de_ent
                _now_ent = _de_ent.now_abs(conn)
            except Exception:
                _now_ent = None
            for cid in _on_struct:
                if cid not in _alive:
                    continue
                _sealed = False
                if _now_ent is not None:
                    try:
                        from db import door_locks as _dl_ent
                        _sealed = _dl_ent.sealed_against(
                            conn, cid, _entry_room, _now_ent, locations)
                    except Exception as exc:
                        print(f"[seed] sealed check skipped for {cid}: {exc}")
                if _sealed:
                    print(f"[seed] {_char_name(conn, cid)} kept out of "
                          f"{_entry_room}: sealed")
                    continue
                locations[cid] = _entry_room
                moved += 1

    if rooms_meta:
        try:
            from db import infant_care as _ic_cr
            _ic_cr.ensure_cradles_and_nursery(conn, struct_id)
        except Exception as exc:
            print(f"[seed] cradle/nursery check skipped: {exc}")

    return {"fort_id": fort_id, "structure_rooms": structure_rooms,
            "placeholder_ids": placeholder_ids, "moved": moved}


def settle_infants(conn, infant_ids, locations, rooms, nurses=()):
    """A babe in arms is where her carer is or in her cradle (bug inbox 11-30).

    Carried infants stay locked to their carrier (never teleported away!).
    Uncarried infants left alone outside their cradle room with no mother or
    nurse present are safely settled back to their cradle room (off-screen /
    safety net)."""
    ids = sorted(c for c in infant_ids if locations.get(c) in rooms)
    if not ids:
        return 0
    carried_map = {}
    try:
        from db import infant_care as _ic_si
        carried_map = _ic_si.all_carried(conn)
    except Exception:
        _ic_si = None
    beds, mothers = {}, {}
    r = conn.execute("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                     "WHERE c.id IN $ids RETURN c.id, r.id", {"ids": ids})
    while r.has_next():
        c, rid = r.get_next()
        beds.setdefault(c, rid)
    for q in ("MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) "
              "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id",
              "MATCH (c:Character)-[:IS_CHILD_OF]->(m:Character) "
              "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id"):
        r = conn.execute(q, {"ids": ids})
        while r.has_next():
            c, m = r.get_next()
            mothers.setdefault(c, m)
    nurse_rooms = {locations.get(n) for n in nurses} - {None}
    moved = 0
    for c in ids:
        car = carried_map.get(c)
        if car:
            car_loc = locations.get(car)
            if car_loc:
                if locations.get(c) != car_loc:
                    locations[c] = car_loc
                    moved += 1
                continue
            if _ic_si is not None:
                _ic_si.settle_carried(conn, car, reason="carrier_absent")
        here = locations.get(c)
        cradle = beds.get(c)
        m_loc = locations.get(mothers.get(c))
        if here == cradle or here in nurse_rooms or (m_loc and m_loc == here):
            continue
        if cradle in rooms:
            locations[c] = cradle
            moved += 1
        elif m_loc in rooms:  # no cradle in the castle: in her mother's arms
            locations[c] = m_loc
            moved += 1
    return moved
