"""Eyeshot — who can perceive what just happened in a room.

There were four answers to that in this codebase and no agreement among them:

  drama_engine   resolves the roster off the schedule oracle, then a
                 NOTICE_PUBLIC/PRIVATE hash gate
  deed_engine    `npcs[:4]` (gone with the lord's free-text solo deed box, 2026-10-06)
  crime_actions  a sight_chance roll per co-present observer
  act_engine     a raw scan of `locations` -- with no asleep check, so a soul
                 sleeping through a bolted door "remembered" the bolt

masked_presence calls itself "the ONE door", but its scope is placeholders
only (its query filters on is_placeholder = true). This is the general one.

It answers ONE question -- who is in a position to perceive -- and deliberately
not "did they notice", which stays with sneak_state's dice. Everything here
composes primitives that already exist; the value is that they are finally
composed the same way every time, so the memory text is written from the
WITNESS's knowledge rather than from whatever each lane happened to reach for.

SLEEPERS ARE EXCLUDED BY DEFAULT. That is the whole reason _observer_state
exists, and forgetting it is how a sleeping body ends up with a memory.
"""
import math


def _grounds_of(conn, node_id):
    """Outdoor grounds node for `node_id` (works even when move_engine._conn is None)."""
    import json as _json
    import move_engine as _me
    if not node_id:
        return None
    if _me._conn is not None:
        return _me.grounds_of(node_id)
    try:
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob",
            {"id": str(node_id)})
        if not res.has_next():
            return None
        n_type, blob = res.get_next()
        if n_type in _me.OUTDOOR_TYPES:
            return str(node_id)
        if n_type == "Hamlet":
            from db import location_chain as _lc
            return _lc.hamlet_fort_of_blob(blob)
        if n_type == "Room":
            b = _json.loads(blob) if isinstance(blob, str) else (blob or {})
            if isinstance(b, dict) and ({b.get("room_role"), b.get("plan_key")}
                                        & _me.GROUNDS_ROOM_KEYS):
                from db import location_chain as _lc
                return _lc.fort_of_location(conn, node_id)
    except Exception:
        return None
    return None


def _street_sight(conn, room_id, actor_cid, locations, *, allow_player_actor=False, now_min=None):
    """Outdoor street sight within earshot.SEEN_M of `actor_cid` outside the lord's scope (W4.4, G#16).
    Returns `(cut_locations, street_rooms, is_street_fn)` or `None` when room rules keep running.
    Fails closed when the actor has no spot."""
    import json as _json
    import move_engine as _me
    from db import drama_engine as _de, earshot as _ear, generate_on_demand as _god, lieges as _lieges, npc_scene as _ns

    def _link(nid):
        try:
            return _me.castle_link(nid) if _me._conn is not None else _god.castle_link(conn, nid)
        except Exception:
            return None

    direct_scene = _ear.scene_of(conn, room_id)
    town = direct_scene
    if town is None:
        # Bailey room of a drawn castle or estate/lone fort (W4 B5): resolve via its grounds node.
        g = _grounds_of(conn, room_id)
        if g:
            town = _ear.scene_of(conn, g)
        if town is None:
            return None
    pid_now = _ns._player_id_now() or _lieges.player_id(conn)
    if not allow_player_actor and pid_now and actor_cid == pid_now:
        return None
    link = _link(town)
    fort = link["fort_id"] if isinstance(link, dict) and link.get("town_id") == town else None
    hamlet = _ear._hamlet_id(fort) if isinstance(link, dict) and link.get("estate") and fort else None
    grounds_rooms = {r for r in (room_id, town, fort, hamlet) if r}
    if fort:
        try:
            from db import roster as _roster
            tree = _roster.fort_tree_ids(conn, fort)
            if _me._conn is not None:
                grounds_rooms |= {rm for rm in tree if _me.on_grounds(rm, fort)}
            elif tree:
                res = conn.execute(
                    "MATCH (l:LocationNode) WHERE l.id IN $ids AND l.type = 'Room' "
                    "RETURN l.id, l.blob", {"ids": sorted(tree)})
                while res.has_next():
                    rm, blob = res.get_next()
                    try:
                        b = _json.loads(blob) if isinstance(blob, str) else (blob or {})
                    except Exception:
                        b = {}
                    if isinstance(b, dict) and ({b.get("room_role"), b.get("plan_key")}
                                                & _me.GROUNDS_ROOM_KEYS):
                        grounds_rooms.add(rm)
        except Exception as exc:
            print(f"[eyeshot] bailey grounds unread for {fort}: {exc}")

    def _is_street(rm):
        if not rm:
            return False
        if rm in grounds_rooms:
            return True
        return _me._conn is not None and _ear.on_scene(rm, town, link=link)

    sc = _ns.live()
    spot = (_ns.talk_spot()
            if sc and actor_cid in _ns.member_cids(sc) and sc.get("room") == room_id else None)
    if direct_scene is None and spot is None:
        # Keep courtyard/bailey Room walked in InteriorTier (not a /life outdoor node):
        # never trigger a cold /life; stay on room sight unless a warm street map exists.
        _now_ss = now_min if now_min is not None else _de.now_abs(conn)
        if _ear.fresh_spots(town, _now_ss) is None:
            return None
    street_cids = [c for c, r in (locations or {}).items() if _is_street(r)]
    # Project bailey/fort/hamlet grounds onto `town` so npc_scene.street_spots
    # (which checks on_grounds(..., town) only) resolves their real spots from
    # earshot.spot_map(conn, town); `kept` below keeps their true locations.
    _loc_sp = dict(locations or {})
    for c in street_cids:
        _loc_sp[c] = town
    if pid_now and _is_street((locations or {}).get(pid_now)):
        _loc_sp[pid_now] = town
    try:
        lord, spots = _ns.street_spots(conn, town, street_cids, pid_now, _loc_sp)
        spots = spots or {}
    except Exception as exc:
        print(f"[eyeshot] street sight failed for {room_id}: {exc}")
        return None if direct_scene is None else ({}, set(), _is_street)
    if spot is None:
        spot = lord if (pid_now and actor_cid == pid_now) else spots.get(actor_cid)
    if spot is None:
        if direct_scene is None:
            return None
        return {c: r for c, r in (locations or {}).items()
                if c == actor_cid and _is_street(r)}, set(), _is_street
    seen_m = _ear.SEEN_M
    near = lambda pt: pt is not None and math.hypot(pt[0] - spot[0], pt[1] - spot[1]) <= seen_m

    def _pt_of(c):
        return lord if (pid_now and c == pid_now) else spots.get(c)

    kept = {c: r for c, r in (locations or {}).items()
            if not _is_street(r) or c == actor_cid
            or near(_pt_of(c))
            or (direct_scene is None and r == room_id and _pt_of(c) is None)}
    return kept, {r for r in kept.values() if _is_street(r)}, _is_street


def who_sees(conn, room_id, actor_cid, locations, now_min, *,
             include_player=True, include_adjacent=False, limit=12):
    """Everyone who can perceive an act in `room_id`.

    -> [{"cid", "name", "shown_name", "role", "is_placeholder",
         "asleep", "on_watch", "identifies", "as_seen", "adjacent"}]
       sorted by cid, so a witness list is deterministic.

    `as_seen` is how THIS witness would name the actor: their real name when
    the witness both knows it and has met them, else the apparent descriptor.
    That single field is what the four lanes above each re-derived slightly
    differently.
    """
    if not room_id:
        return []
    from db import sneak_state

    rooms = [room_id]
    if include_adjacent:
        try:
            rooms.extend(sneak_state._adjacent_rooms(conn, room_id))
        except Exception:
            pass
    # A TOWN STREET (db/earshot, PLAN_EARSHOT P1c): a street's room is the whole town, so the
    # eye reaches SEEN_M of the lord - the drawn castle's open bailey included - not the town.
    # Only inside the lord's scoped talk; sleep, watch and the rest below are unchanged.
    street = None
    try:
        from db import earshot as _ear
        street = _ear.current()
        if street is not None and (street.mode != "street"
                                   or not street.street_room(room_id)):
            street = None
    except Exception:
        street = None
    npc_street_fn = None
    if street is not None:
        locations = {c: r for c, r in (locations or {}).items()
                     if not street.street_room(r) or c == street.pid or street.sees(c)}
        rooms = sorted(set(rooms) | {r for r in locations.values()
                                     if street.street_room(r)})
    elif actor_cid:
        try:
            hit = _street_sight(conn, room_id, actor_cid, locations, now_min=now_min)
        except Exception as exc:
            print(f"[eyeshot] street sight skipped for {room_id}: {exc}")
            hit = None
        if hit is not None:
            locations, street_rooms, npc_street_fn = hit
            rooms = sorted(set(rooms) | street_rooms)

    try:
        members = sneak_state.roster_for_rooms(conn, locations, rooms)
    except Exception:
        return []

    # roster_for_rooms excludes the Player by design, so add them back when
    # they are standing right there — the player is a witness like any other.
    if include_player:
        try:
            for cid, rm in (locations or {}).items():
                if rm not in rooms or cid == actor_cid:
                    continue
                if any(m.get("cid") == cid for m in members):
                    continue
                res = conn.execute(
                    "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
                    {"id": cid})
                if res.has_next():
                    nm, roles = res.get_next()
                    if "Player" in (roles or []):
                        members.append({"cid": cid, "name": nm,
                                        "roles": roles, "role_key": "player",
                                        "is_placeholder": False})
        except Exception:
            pass

    # _observer_state reads the schedule oracle, so it wants the clock.
    hour = (now_min % 1440) // 60
    day_key = None
    try:
        from db import drama_engine
        day_key = drama_engine.date_of_abs(now_min).isoformat()
    except Exception:
        pass

    # The actor's true name, fetched ONCE: `as_seen` is how a witness names
    # the ACTOR, and reading it off the witness's own roster row instead
    # wrote memories in which the witness saw HIMSELF do the deed — caught
    # by pose_probe the first time a memory carried the field.
    actor_name = None
    try:
        res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name",
                           {"id": actor_cid})
        if res.has_next():
            actor_name = res.get_next()[0]
    except Exception:
        pass

    out = []
    for m in members:
        cid = m.get("cid")
        if not cid or cid == actor_cid:
            continue
        if (locations or {}).get(cid) not in rooms:
            continue
        asleep = on_watch = False
        try:
            st = sneak_state._observer_state(m, hour, day_key) or {}
            asleep = bool(st.get("asleep"))
            on_watch = bool(st.get("on_watch"))
        except Exception:
            pass
        # A sleeping body perceives nothing. This is the check act_engine's
        # bolt broadcast never made.
        if asleep:
            continue
        identifies = False
        try:
            identifies = bool(sneak_state.witness_identifies(conn, cid,
                                                             actor_cid))
        except Exception:
            pass
        as_seen = actor_name or "someone"
        if not identifies:
            try:
                as_seen = sneak_state.apparent_descriptor(conn, actor_cid)
            except Exception:
                as_seen = "someone"
        w_room = (locations or {}).get(cid)
        on_other_street = bool(npc_street_fn is not None
                               and w_room != room_id
                               and npc_street_fn(w_room))
        row = {
            "cid": cid,
            "name": m.get("name"),
            "shown_name": m.get("name"),
            "role": m.get("role_key"),
            "is_placeholder": bool(m.get("is_placeholder")),
            "asleep": asleep,
            "on_watch": on_watch,
            "identifies": identifies,
            "as_seen": as_seen,
            "adjacent": (w_room != room_id
                         and not (street is not None
                                  and street.street_room(w_room))
                         and not on_other_street),
        }
        if on_other_street:
            row["on_street"] = True
        out.append(row)
    out.sort(key=lambda w: w["cid"])
    return out[:limit]


def tell_the_room(conn, M, room_id, actor_cid, actor_name, history_line,
                  locations, now_min, *, limit=12, exclude=(),
                  unless_heard=False):
    """The cheap eighty percent of "everyone in eyeshot knows", and the part
    that should always have been here.

    perform_act already composes a third-person beat -- "*Godwin settles onto
    the bench.*" -- and then throws it away for everyone who is not in the
    player's active parley. The bracket path discarded it outright. So a
    servant standing three feet from you as you knelt learned nothing, ever.

    This puts the beat in front of every soul who could see it, through the
    same in-process feed the next dialogue prompt already reads. ZERO database
    writes: nothing is remembered, so nothing can flood the 40-memory prune —
    but a soul who was in the room when it happened can speak to it on their
    very next turn, which is what "in eyeshot" means in play.

    `exclude`: souls who already have the line by another door (a background
    scene's own members, the lord in his own box) - never told twice. WORDS
    STAY PRIVATE; BODIES DO NOT (user, 2026-10-06): a WHISPERED talk's stage
    lines (a hand laid, a seat taken, a let-go) come through here to every
    awake soul in the room outside the talk - its speech never does.

    `unless_heard`: skip a soul whose feed already ends in this very line
    (the last few entries) - for a caller that cannot know whether another
    door (perform_act's own tell for a seat taken) put it there first. Off by
    default: a line told twice by two lanes is those lanes' business.
    """
    if not history_line:
        return 0
    told = 0
    try:
        seen = who_sees(conn, room_id, actor_cid, locations, now_min,
                        limit=limit)
        already = set(getattr(M, "active_parley_members", ()) or ())
        already |= set(exclude or ())
        for w in seen:
            cid = w["cid"]
            # Parley members already get it through the transcript.
            if cid in already:
                continue
            if unless_heard:
                _feed = list(M.witnessed_history.get(cid) or ())[-8:]
                if any(str(_t) == history_line for _n, _t in _feed):
                    continue
            M.witnessed_history.setdefault(cid, []).append(
                (actor_name, history_line))
            told += 1
    except Exception as exc:
        print(f"[eyeshot] telling the room skipped: {exc}")
    return told


# ---------------------------------------------------------------------------
# The whitelist — which poses are worth an actual MEMORY.
#
# tell_the_room above is "see it now": everyone present can speak to the beat
# on their next turn, and nothing is written. This is "remember only what
# matters": four rows, and NOTHING else — twenty sits in a hall still write
# zero MemoryNodes, which pose_probe pins. Perception must never flood the
# 40-memory prune and evict the actual story.
# ---------------------------------------------------------------------------

TRANSGRESSION_COOLDOWN_MIN = 120
MAX_NAMED_WITNESSES = 2


def _station_ranks(conn, cids):
    """cid -> rank on posture.STATION_RANK. One query for the whole list.
    The crown is its own station: the player's liege outranks the wardrobe's
    answer — the DERIVED liege (db/lieges.py), not the stamped 'Liege' role,
    so the rank passes to his heir and leaves a deposed man. Any other ruler
    ranks by his wardrobe as before (a visiting count may not take the
    throne). Fails closed — an unresolved soul ranks 0 and never qualifies."""
    from db import outfit_store, posture
    out = {}
    if not cids:
        return out
    try:
        from db import lieges
        crown = lieges.player_liege(conn)
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.is_noble, false), c.roles",
            {"ids": [c for c in cids if c]})
        while res.has_next():
            cid, is_noble, roles = res.get_next()
            st = ("ruler" if (crown and cid == crown)
                  else outfit_store.station_of(bool(is_noble), roles))
            out[cid] = posture.STATION_RANK.get(st, 0)
    except Exception:
        pass
    return out


def _with_actor(conn, actor_cid, cid, now_min):
    """Is `cid` WITH the actor - the partner of his held pose (an embrace, a
    kiss, an intimate or coupled hold), sharing his bed or seat, or standing
    in a parley with him? bf1107 A-MEMORY-1 (user 11-07: Ymma's memories said
    she 'Found Duke Duncan shut behind another's bolted door in Ymma's
    Chamber' - her own room, where she had invited him): such a soul is no
    witness to a transgression, she is the other half of it. Fails closed
    toward 'not with' (an unreadable store keeps the old behaviour)."""
    if not actor_cid or not cid or actor_cid == cid:
        return False
    try:
        from db import idle_engine as _ie
        for a, b in ((actor_cid, cid), (cid, actor_cid)):
            if b in ((_ie.pose_of(a) or {}).get("partners") or ()):
                return True
        members = _ie._parley_members()
        if actor_cid in members and cid in members:
            return True
    except Exception:
        pass
    try:
        from db import pose_book as _pb
        sa = _pb.split_slot((_pb.get(conn, actor_cid, now_min) or {})
                            .get("station"))[0]
        sb = _pb.split_slot((_pb.get(conn, cid, now_min) or {})
                            .get("station"))[0]
        if sa and sa == sb:
            return True
    except Exception:
        pass
    return False


def remember_if_transgression(conn, M, room_id, actor, act, locations,
                              now_min):
    """Write a real memory for a pose ONLY when the pose itself is a story.

    Row 1  'lie'  on a bed in a chamber that is not yours        -> EventNode
    Row 2  'kneel' before a higher station                       -> memory
    Row 3  any pose in a room you hold an 'avoid' order against  -> memory
    Row 4  any pose inside a bolted chamber not your own         -> EventNode

    At most two NAMED witnesses (they identify the actor and are no
    placeholders — a masked soul cannot testify to a face); the player's own
    eyes are the screen and get no row. 120 minutes of cooldown per
    (soul, row). Importance stays BELOW memory_hygiene's keep-forever floor
    (8): remembered for a while, then let go, like anything seen once.
    """
    pid = (actor or {}).get("id")
    if not room_id or not pid:
        return 0
    try:
        from db import door_locks, drama_engine, order_engine
        from db import door_state as overlay
        from db import sneak_state

        room_row = {}
        try:
            room_row = door_locks._room_row(conn, room_id) or {}
        except Exception:
            pass
        owners = [c for c in ((room_row.get("blob") or {})
                              .get("owner_cids") or []) if c]
        room_name = room_row.get("name") or "the chamber"

        rows = []          # (key, juiciness, mint_event, text template)
        if act == "lie" and owners and pid not in owners:
            rows.append(("strange_bed", 6, True,
                         "Saw {seen} stretched out on a bed in {room} "
                         "that was never theirs."))
        if act == "kneel":
            rows.append(("knee_bent", 5, False,
                         "Watched {seen} sink to their knees before their "
                         "betters in {room}."))
        rec = None
        try:
            rec = order_engine.active_order(conn, pid, now_min)
        except Exception:
            pass
        if rec and rec.get("kind") == "avoid" and rec.get("room") == room_id:
            rows.append(("defied_order", 5, False,
                         "Saw {seen} linger in {room} after being ordered "
                         "out of it."))
        if owners and pid not in owners:
            bolted_in = False
            try:
                for adj in sneak_state._adjacent_rooms(conn, room_id):
                    if overlay.bolted_against(conn, adj, room_id, now_min):
                        bolted_in = True
                        break
            except Exception:
                pass
            if bolted_in:
                rows.append(("behind_the_bolt", 6, True,
                             "Found {seen} shut behind another's bolted "
                             "door in {room}."))
        # bf1107 A-MEMORY-1: a room's owner who is WITH the actor (his partner
        # in a hold or a bed, or in a parley with him) has welcomed him - his
        # lying on her bed or shutting her door is not 'another's' and not
        # 'never theirs'. The two ownership rows are dropped; knee_bent and
        # defied_order are about the actor's own act and stay.
        if owners and any(
                (locations or {}).get(o) == room_id
                and _with_actor(conn, pid, o, now_min) for o in owners):
            rows = [r for r in rows
                    if r[0] not in ("strange_bed", "behind_the_bolt")]
        if not rows:
            return 0

        cool = getattr(M, "pose_memory_cooldown", None)
        if cool is None:
            cool = {}
            M.pose_memory_cooldown = cool
        rows = [r for r in rows
                if int(now_min) - cool.get((pid, r[0]), -10**9)
                >= TRANSGRESSION_COOLDOWN_MIN]
        if not rows:
            return 0

        seen = who_sees(conn, room_id, pid, locations, now_min)
        named = [w for w in seen
                 if w["identifies"] and not w["is_placeholder"]
                 and w.get("role") != "player"]
        # bf1107 A-MEMORY-1: the actor's own partner is never his witness.
        named = [w for w in named
                 if not _with_actor(conn, pid, w["cid"], now_min)]
        if not named:
            # Unwitnessed is unremembered — but the cooldown does NOT arm,
            # so the first soul to walk in on a held pose still gets a row
            # via the next act. (A held pose re-acts through the book.)
            return 0

        wrote = 0
        for key, juice, mint_event, tmpl in rows:
            picked = named
            if key == "knee_bent":
                # A knee only matters bent before a BETTER. Outranked
                # witnesses testify first; nobody outranked, no row.
                ranks = _station_ranks(conn, [pid] + [w["cid"] for w in named])
                mine = ranks.get(pid, 0)
                above = [w for w in named if ranks.get(w["cid"], 0) > mine]
                if not above:
                    continue
                picked = above
            picked = picked[:MAX_NAMED_WITNESSES]

            ev_id = f"ev_pose_{key}_{pid[:8]}_{int(now_min)}"
            if mint_event:
                try:
                    import json as _json
                    conn.execute(
                        """
                        CREATE (e:EventNode {id: $id, description: $d,
                            type: 'pose_transgression', fort_id: '',
                            room_id: $room, room_name: $rn,
                            subject_id: $subj, target_id: '',
                            thread_id: '', template_key: $key,
                            state: 'occurred', juiciness: $j,
                            is_public: false, abs_minute: $abs,
                            duration_min: 0, created_date: $day,
                            rumor_t0: 0, detail: $detail})
                        """,
                        {"id": ev_id,
                         "d": tmpl.format(seen=(actor.get("name")
                                                or "someone"),
                                          room=room_name),
                         "room": room_id, "rn": room_name, "subj": pid,
                         "key": key, "j": juice, "abs": int(now_min),
                         "day": drama_engine.date_of_abs(now_min),
                         "detail": _json.dumps({"act": act})})
                except Exception:
                    pass
            for w in picked:
                ev = {"id": ev_id, "abs_minute": int(now_min),
                      "juiciness": juice, "subject_id": pid,
                      "target_id": (rec.get("by") or ""
                                    if key == "defied_order" else ""),
                      "room_id": room_id}
                drama_engine._witness_memory(
                    conn, ev, {"cid": w["cid"]},
                    tmpl.format(seen=w["as_seen"], room=room_name))
                wrote += 1
            cool[(pid, key)] = int(now_min)
        return wrote
    except Exception as exc:
        print(f"[eyeshot] transgression row skipped: {exc}")
        return 0


# ---------------------------------------------------------------------------
# THE ROOM SEES A LOVER'S HAND (user, 2026-10-06).
#
# "People in the same room can see these actions even if the people in the
# parley are whispering. It will be a great mechanic for getting caught doing
# things later in crimes and punishment." Words stay private; bodies do not:
# tell_the_room above carries the stage line to everyone awake in the room.
# This is the other half - a real MEMORY, and only for a ROMANTIC act between
# two souls who are NOT openly bound. A stroke or caress that landed, or a
# kiss, an embrace, be_intimate or lie_together that was TAKEN. A married pair
# (MARRIED_TO) or a lord and his concubine (CONCUBINE_OF), either direction,
# are nobody's scandal and write nothing; a secret lover (IS_LOVER), a kinsman,
# an affair are remembered.
#
# Nothing here turns the memory into an accusation, a rumour or a KNOWS_FACT
# (the gossip lane is shut, docs/OPEN_ITEMS.md): it is the SEED the justice
# side will read later.
# ---------------------------------------------------------------------------

# The memory's text, per act. {seen}/{other}: how THIS witness names each soul
# (who_sees's as_seen logic); {room}: scene_context.room_phrase of its name.
ROMANCE_SIGHT_TEXT = {
    "stroke": "Saw {seen} stroke {other} in {room}, as a lover would.",
    "caress": "Saw {seen} caress {other} in {room}, as a lover would.",
    "kiss": "Saw {seen} and {other} kiss in {room}.",
    "embrace": "Saw {seen} and {other} in a lover's embrace in {room}.",
    "be_intimate": "Saw {seen} and {other} lying together in {room}.",
    "lie_together": "Saw {seen} and {other} lying together in {room}.",
    # Opus to review: jealousy J2 heat evidence - a hand held, a bed shared (adult pairs only, below)
    "hold_hands": "Saw {seen} and {other} holding hands in {room}.",
    "lie_beside": "Saw {seen} lying beside {other} in {room}.",
}
# hold_hands is a FRIENDLY act with a minor party (contact_engine.is_romantic) and lie_beside is a bed:
# both are remembered for adult pairs only (a missing birthday counts as not grown).
ROMANCE_SIGHT_ADULT_ONLY = ("hold_hands", "lie_beside")
# drama_engine._witness_memory's importance = min(9, 3 + juiciness // 2): 8 ->
# 7, below memory_hygiene's keep-forever floor (8) like every sight here.
ROMANCE_SIGHT_JUICINESS = 8
# One memory per (witness, pair) in this window - however many hands, however
# many kisses: a caress and a kiss in one minute is one thing seen.
ROMANCE_SIGHT_COOLDOWN_MIN = TRANSGRESSION_COOLDOWN_MIN


def openly_bound(conn, a_cid, b_cid):
    """Are these two OPENLY bound - MARRIED_TO or CONCUBINE_OF, either
    direction? (IS_LOVER is the secret kind and is not asked.)

    Fails CLOSED toward silence: a MARRIED_TO read that throws answers True
    (a memory that accuses a married pair is worse than one not written).
    CONCUBINE_OF is a LAZY table - a world that never minted one has no such
    table, and the read throwing there means no concubine bond."""
    if conn is None or not a_cid or not b_cid:
        return True
    for rel, lazy in (("MARRIED_TO", False), ("CONCUBINE_OF", True)):
        try:
            res = conn.execute(
                f"MATCH (x:Character {{id: $a}})-[:{rel}]-"
                f"(y:Character {{id: $b}}) RETURN count(*)",
                {"a": a_cid, "b": b_cid})
            if res.has_next() and (res.get_next()[0] or 0) > 0:
                return True
        except Exception as exc:
            if not lazy:
                print(f"[eyeshot] {rel} unreadable, no sight written: {exc}")
                return True
    return False


def _bound_to_either(conn, cid, a_cid, b_cid):
    """Is `cid` bound to either soul - a spouse, a concubine (or their patron), or a lover (jealousy J2: the
    souls with a heart in the act)? A lover read that throws means not bound."""
    if openly_bound(conn, cid, a_cid) or openly_bound(conn, cid, b_cid):
        return True
    for other in (a_cid, b_cid):
        try:
            res = conn.execute("MATCH (x:Character {id: $a})-[:IS_LOVER]-(y:Character {id: $b}) "
                               "RETURN count(*)", {"a": cid, "b": other})
            if res.has_next() and (res.get_next()[0] or 0) > 0:
                return True
        except Exception:
            pass
    return False


def remember_romantic_sight(conn, M, room_id, actor_cid, other_cid, kind,
                            locations, now_min):
    """A real memory, for the souls who SAW a romantic act between two who
    are not openly bound (an openly bound pair is seen only by the souls bound
    to one of them - a co-wife, a concubine: jealousy J2). `kind` is a ROMANCE_SIGHT_TEXT key (a stroke or
    caress that landed; a kiss, embrace, be_intimate or lie_together that was
    taken - `lie_with` is read as lie_together); `actor_cid` did it to
    `other_cid` (the offerer first, for a deed of two).

    The caps are remember_if_transgression's: at most MAX_NAMED_WITNESSES
    witnesses, and only ones who IDENTIFY BOTH souls and are no placeholders
    (a masked stranger cannot testify to a face); never the two souls
    themselves; sleepers are no witnesses (who_sees). A cooldown per
    (witness, pair) - stamped only on the witnesses who received the memory.
    Witnesses bound to either soul (spouse, concubine, lover) are picked
    first within the cap. Importance 7.

    THE PLAYER, when he stands in the room and the act is not his own, is a
    witness OUTSIDE that cap (Past as Deeds D5, R12): the deed is recorded
    with him as a seer ('saw' when he can put names to both, else
    'saw_unknown') and he gets NO MemoryNode - his record is KNOWS_DEED and the
    journal. The NPC rows are exactly as before.

    Returns the memories written. Never raises."""
    try:
        from db import contact_engine as _ce_rs
        kind = _ce_rs.canonical_what(kind)
    except Exception:
        pass
    tmpl = ROMANCE_SIGHT_TEXT.get(kind)
    if (not tmpl or not room_id or not actor_cid or not other_cid
            or actor_cid == other_cid):
        return 0
    try:
        bound_pair = openly_bound(conn, actor_cid, other_cid)
        if kind in ROMANCE_SIGHT_ADULT_ONLY:
            try:
                from db import contact_engine as _ce_ad
                if _ce_ad.romance_barred(conn, actor_cid, other_cid):
                    return 0
            except Exception:
                return 0
        from db import drama_engine, sneak_state
        import scene_context

        seen = who_sees(conn, room_id, actor_cid, locations, now_min)
        named = []
        player_w = None
        for w in seen:
            if bound_pair and not _bound_to_either(conn, w["cid"], actor_cid, other_cid):
                # An openly bound pair is nobody's scandal - except to one
                # bound to either of them (jealousy J2: a co-wife, a
                # concubine or a lover watching her husband with ANOTHER wife
                # still sees it). A bystander bound to neither writes nothing.
                continue
            if w.get("role") == "player":
                if w["cid"] != other_cid:
                    player_w = w
                continue
            if (w["cid"] == other_cid
                    or w["is_placeholder"] or not w["identifies"]):
                continue
            if not sneak_state.witness_identifies(conn, w["cid"], other_cid):
                continue
            named.append(w)
        if not named and not player_w:
            return 0
        pair = tuple(sorted((actor_cid, other_cid)))
        cool = getattr(M, "romance_sight_cooldown", None)
        if cool is None:
            cool = {}
            M.romance_sight_cooldown = cool
        fresh = [w for w in named
                 if int(now_min) - cool.get((w["cid"], pair), -10**9)
                 >= ROMANCE_SIGHT_COOLDOWN_MIN]
        if len(fresh) > MAX_NAMED_WITNESSES:
            # the souls with a heart in the act (bound to either party) are picked FIRST, so a spouse is never
            # crowded out of the two named witnesses by bystanders who sort ahead of her
            fresh = sorted(fresh, key=lambda w: (
                0 if _bound_to_either(conn, w["cid"], actor_cid, other_cid) else 1, w["cid"]))
        picked = fresh[:MAX_NAMED_WITNESSES]
        if not picked and not player_w:
            return 0

        room_name = ""
        try:
            from db import door_locks
            room_name = (door_locks._room_row(conn, room_id) or {}).get(
                "name") or ""
        except Exception:
            pass
        room = scene_context.room_phrase(room_name) or "the chamber"
        other_name = "someone"
        try:
            res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name",
                               {"id": other_cid})
            if res.has_next():
                other_name = res.get_next()[0] or other_name
        except Exception:
            pass

        ev_id = (f"ev_sight_{kind}_{actor_cid[:8]}_{other_cid[:8]}_"
                 f"{int(now_min)}")
        ev = {"id": ev_id, "abs_minute": int(now_min),
              "juiciness": ROMANCE_SIGHT_JUICINESS,
              "subject_id": actor_cid, "target_id": other_cid,
              "room_id": room_id}
        wrote = 0
        witness_cids = []
        for w in picked:
            # How THIS witness names the other soul: the same rule as
            # who_sees's as_seen for the actor (identified, so a true name;
            # the descriptor is the rule's own fallback).
            other_seen = other_name
            if not sneak_state.witness_identifies(conn, w["cid"], other_cid):
                other_seen = sneak_state.apparent_descriptor(conn, other_cid)
            drama_engine._witness_memory(
                conn, ev, {"cid": w["cid"]},
                tmpl.format(seen=w["as_seen"], other=other_seen, room=room))
            wrote += 1
            witness_cids.append(w["cid"])
        try:
            from db import deeds
            # A seen kiss is the tenderness deed; a seen embrace, stroke or
            # caress is a memory only (user, 2026-10-21: the kiss is the line).
            _kind = ("intimacy" if kind in ("be_intimate", "lie_together")
                     else "tenderness" if kind == "kiss" else None)
            # an openly bound pair is no deed (record_intimacy would also
            # decline it): their sight is a memory, nothing more
            _did = None if (_kind is None or bound_pair) else deeds.record_intimacy(conn, actor_cid, other_cid,
                                         place_id=room_id or "",
                                         minute=now_min, kind=_kind,
                                         witnesses=witness_cids,
                                         consummated=(kind == "lie_together"))
            if _did and player_w:
                # the lord SAW it: a deed he knows (a matter for him), no
                # memory written, his heart unscored (deeds.react)
                _both = (player_w.get("identifies")
                         and sneak_state.witness_identifies(
                             conn, player_w["cid"], other_cid))
                deeds.learn(conn, player_w["cid"], _did,
                            "saw" if _both else "saw_unknown", now_min,
                            queue=False)
        except Exception as exc:
            print(f"[deeds] sight deed skipped: {exc}")
        # The sight is spent only for the witnesses who RECEIVED it: one crowded out of the cap can still
        # see the next (the cooldown never locks out a soul who got nothing).
        for w in picked:
            cool[(w["cid"], pair)] = int(now_min)
        return wrote
    except Exception as exc:
        print(f"[eyeshot] romantic sight skipped: {exc}")
        return 0
