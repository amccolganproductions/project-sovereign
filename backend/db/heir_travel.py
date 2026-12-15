"""Heir travel & placement on succession (Epic A, Phase A3 — The Ride Home).

When the player's character dies and play continues as a ruler of his house:
- The dead man's road party (if any) becomes an `npc_return` journey led by a
  surviving companion (or is dropped if none survive), with `new_pid` removed.
- The dead man's standing `pending_trip` (refunded), ride summons, and
  `last_trip` are cleared via `travel_api.clear_dead_player_travel`.
- If `new_pid` is a prisoner (`dungeon.edge_of`), he stays where he is and
  `bring_home` returns `{"stay": "prisoner"}`.
- Otherwise `new_pid` is detached from any `HostNode` command/knight/levy slot,
  any NPC journey party, and any guest residency (`noble_visits` / `guests_state`).
- If `new_pid` is at the seat's fort, he is placed in a `Room` (the lord's
  bedchamber if he now owns it, else the great hall / entrance room — never a
  `Structure` id) via `move_engine.place_player`.
- If `new_pid` is elsewhere, a real player journey home to the seat is started
  through `travel_api.plan_confirm` and `travel_api.travel_set_out`.
"""
import json

from db import dungeon
from db import journey_runtime

# Remembers where `new_pid` was riding if `convert_dead_party` detached him
# from the dead man's road party before `bring_home` inspects his location.
_detached_locs = {}
# Heirs detached from a voyage (their cid): the road home from a quay is by land or not at all.
_detached_by_sea = set()
# The synthetic rooms of the road: standing in one is standing nowhere (no map node to ride from).
TRAVEL_NON_PLACES = ("loc_travel_camp", "loc_travel_camp_room",
                     "loc_travel_column", "loc_travel_column_room",
                     "loc_travel_deck", "loc_travel_deck_room")


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    rows = _rows(conn, q, params)
    return rows[0] if rows else None


def _load_journeys(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    raw = row[0] if row else ""
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (TypeError, ValueError):
        return []


def _save_journeys(conn, journeys):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(journeys)})


def _living_set(conn, cids):
    cids = [c for c in dict.fromkeys(cids or []) if c]
    if not cids:
        return set()
    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": cids},
    )
    return {r[0] for r in rows}


def _name_of(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (row[0] if row and row[0] else None) or cid


def _place_edge_only(conn, cid, loc_id):
    if not cid or not loc_id:
        return
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})


def _rebed_edge_only(conn, cid, room_id):
    if not cid:
        return
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                 {"id": cid})
    if room_id:
        conn.execute("MATCH (c:Character {id: $id}), (rm:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(rm)", {"id": cid, "r": room_id})


def _is_dead(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row and row[0])


def _resolve_old_pid(conn, old_pid=None, new_pid=None):
    if old_pid:
        return old_pid
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.succession")
        raw = row[0] if row else ""
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("old_pid"):
                # A LIVING deposed lord is no corpse: his journey is his own, free to ride (the
                # succession record names him, but cause 'deposed' / not is_dead means no dead party).
                if data.get("cause") == "deposed" or not _is_dead(conn, data["old_pid"]):
                    return None
                return data["old_pid"]
    except Exception:
        pass
    for j in _load_journeys(conn):
        if not isinstance(j, dict) or j.get("v") != 2:
            continue
        leader = (j.get("party") or {}).get("leader") or j.get("char_id")
        if j.get("is_player") and leader and leader != new_pid:
            return leader
    return None


def _resolve_new_pid(conn, old_pid=None, new_pid=None):
    if new_pid:
        return new_pid
    try:
        row = _one(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1",
        )
        if row and row[0] and row[0] != old_pid:
            return row[0]
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.succession")
        raw = row[0] if row else ""
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("new_pid"):
                return data["new_pid"]
    except Exception:
        pass
    return None


def _journey_place(conn, j, seat_fort=None):
    """Best road-capable place for a soul detached from journey `j`."""
    try:
        from db.journey_runtime import current_stop
        stop = current_stop(j) or {}
        if stop.get("type") in ("inn", "settlement"):
            poi = stop.get("poi_id") or stop.get("id")
            if poi:
                return poi
    except Exception:
        pass
    j_from = j.get("from")
    j_to = j.get("to")
    if j.get("by_sea") or j.get("mode") == "ship":
        # A SUCCESSOR ABOARD (take-ship F10) is brought ashore at the NEARER PORT of the voyage:
        # the far port once she is past the half, else the port she left - never a seat-tree rule
        # (a ship's ends are quays, and "the end not in the seat's tree" says nothing of water).
        try:
            frac = journey_runtime.party_frac(j)
        except Exception:
            frac = 0.0
        return (j_to if frac >= 0.5 and j_to else (j_from or j_to))
    if seat_fort:
        try:
            from db.roster import fort_tree_ids
            seat_tree = set(fort_tree_ids(conn, seat_fort))
        except Exception:
            seat_tree = {seat_fort}
        if j_from and j_from not in seat_tree:
            return j_from
        if j_to and j_to not in seat_tree:
            return j_to
    try:
        frac = journey_runtime.party_frac(j)
    except Exception:
        frac = 0.0
    if frac >= 0.5 and j_to:
        return j_to
    return j_from or j_to


def convert_dead_party(conn, old_pid=None, new_pid=None):
    """If the dead man was on the road, his party becomes an NPC return party
    carrying the body home: `is_player` False, `kind` 'npc_return', `auto` True,
    `pending_event` None, a LIVING companion promoted to `char_id` / party
    leader (or drop the journey if none survive); remove `new_pid` from it if
    he was a companion."""
    new_pid = _resolve_new_pid(conn, old_pid=old_pid, new_pid=new_pid)
    old_pid = _resolve_old_pid(conn, old_pid=old_pid, new_pid=new_pid)
    journeys = _load_journeys(conn)
    if not journeys:
        return None

    seat_fort = _seat_fort_of(conn, new_pid) if new_pid else None
    changed = False
    converted = None
    keep = []

    for j in journeys:
        if not isinstance(j, dict):
            continue
        if j.get("v") != 2:
            if old_pid and j.get("char_id") == old_pid:
                changed = True
                continue
            keep.append(j)
            continue

        party = j.get("party") or {}
        leader = party.get("leader") or j.get("char_id")
        is_dead_party = bool(
            (old_pid and (j.get("char_id") == old_pid or leader == old_pid))
            or (j.get("is_player") and leader and leader != new_pid)
        )
        if not is_dead_party:
            keep.append(j)
            continue

        dead_leader = old_pid or leader
        changed = True

        # If the new player was riding as a companion in the dead man's party,
        # record where the party stood and remove him before promoting a leader.
        if new_pid and (
            new_pid in journey_runtime.party_cids(j)
            or new_pid in (j.get("stash_rooms") or {})
        ):
            _detached_locs[new_pid] = _journey_place(conn, j, seat_fort=seat_fort)
            if j.get("by_sea") or j.get("mode") == "ship":
                _detached_by_sea.add(new_pid)
            journey_runtime.remove_from_party(j, new_pid)

        if dead_leader:
            journey_runtime.remove_from_party(j, dead_leader)

        stash = j.pop("stash_rooms", None) or {}
        for scid, sroom in stash.items():
            if scid not in (dead_leader, new_pid) and sroom:
                _place_edge_only(conn, scid, sroom)

        comps = [c for c in (party.get("companions") or [])
                 if c not in (dead_leader, new_pid)]
        knights = [c for c in (party.get("knights") or [])
                   if c not in (dead_leader, new_pid)]
        guards = [c for c in (party.get("guards") or [])
                  if c not in (dead_leader, new_pid)]
        wounded = [c for c in (party.get("wounded") or [])
                   if c not in (dead_leader, new_pid)]

        alive = _living_set(conn, comps + knights + guards + wounded)
        comps = [c for c in comps if c in alive]
        knights = [c for c in knights if c in alive]
        guards = [c for c in guards if c in alive]
        wounded = [c for c in wounded if c in alive]

        party["companions"] = comps
        party["knights"] = knights
        party["guards"] = guards
        party["wounded"] = wounded
        j["party"] = party

        candidates = comps + knights + guards
        if not candidates:
            # No living survivor in the party — drop the journey.
            continue

        new_leader = candidates[0]
        journey_runtime.remove_from_party(j, new_leader)
        j["char_id"] = new_leader
        j["char_name"] = _name_of(conn, new_leader)
        j["party"]["leader"] = new_leader
        j["is_player"] = False
        j["kind"] = "npc_return"
        j["auto"] = True
        j["pending_event"] = None
        if j.get("state") in ("at_stop", "event"):
            j["state"] = "riding"
        converted = j
        keep.append(j)

    if changed:
        _save_journeys(conn, keep)
    return converted


def _detach_host(conn, new_pid):
    """Detach `new_pid` from any active HostNode command, knight, or levy slot."""
    detached_loc = None
    try:
        rows = _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
            "RETURN h.id, h.knights, h.levy, h.commander_cid, h.loc_id, h.target_loc "
            "ORDER BY h.id",
        )
    except Exception:
        return None
    for hid, k_raw, l_raw, cmd, loc_id, target_loc in rows:
        try:
            knights = json.loads(k_raw or "[]")
        except (TypeError, ValueError):
            knights = []
        try:
            levy = json.loads(l_raw or "[]")
        except (TypeError, ValueError):
            levy = []
        cmd = cmd or ""
        in_k = new_pid in knights
        in_l = new_pid in levy
        is_cmd = cmd == new_pid
        if not (in_k or in_l or is_cmd):
            continue
        keep_k = [c for c in knights if c != new_pid]
        keep_l = [c for c in levy if c != new_pid]
        new_cmd = (keep_k[0] if keep_k else "") if is_cmd else cmd
        conn.execute(
            "MATCH (h:HostNode {id: $id}) "
            "SET h.knights = $k, h.levy = $l, h.commander_cid = $cmd",
            {"id": hid, "k": json.dumps(keep_k), "l": json.dumps(keep_l), "cmd": new_cmd},
        )
        if not detached_loc:
            detached_loc = loc_id or target_loc or None
    return detached_loc


def _detach_npc_journeys(conn, new_pid, seat_fort=None):
    """Detach `new_pid` from any NPC journey party in `GameState.journeys`."""
    journeys = _load_journeys(conn)
    if not journeys:
        return None
    changed = False
    detached_loc = None
    keep = []

    for j in journeys:
        if not isinstance(j, dict):
            continue
        if j.get("v") != 2:
            if j.get("char_id") == new_pid:
                detached_loc = detached_loc or j.get("from") or j.get("to")
                changed = True
                continue
            keep.append(j)
            continue

        party = j.get("party") or {}
        leader = party.get("leader") or j.get("char_id")
        cids = journey_runtime.party_cids(j)
        if new_pid not in cids and j.get("char_id") != new_pid and leader != new_pid:
            keep.append(j)
            continue

        changed = True
        if not detached_loc:
            detached_loc = _journey_place(conn, j, seat_fort=seat_fort)

        journey_runtime.remove_from_party(j, new_pid)

        if leader == new_pid or j.get("char_id") == new_pid:
            comps = [c for c in (party.get("companions") or []) if c != new_pid]
            knights = [c for c in (party.get("knights") or []) if c != new_pid]
            guards = [c for c in (party.get("guards") or []) if c != new_pid]
            alive = _living_set(conn, comps + knights + guards)
            candidates = [c for c in comps + knights + guards if c in alive]
            if not candidates:
                v = j.get("visit") or {}
                for scid, sloc in (v.get("home_locs") or {}).items():
                    if scid != new_pid and sloc:
                        _place_edge_only(conn, scid, sloc)
                for scid, sbed in (v.get("beds") or {}).items():
                    if scid != new_pid:
                        _rebed_edge_only(conn, scid, sbed)
                continue
            new_leader = candidates[0]
            journey_runtime.remove_from_party(j, new_leader)
            j["char_id"] = new_leader
            j["char_name"] = _name_of(conn, new_leader)
            j["party"]["leader"] = new_leader
            if isinstance(j.get("visit"), dict) and j["visit"].get("leader") == new_pid:
                j["visit"]["leader"] = new_leader

        keep.append(j)

    if changed:
        _save_journeys(conn, keep)
    return detached_loc


def _detach_guest_stays(conn, new_pid):
    """Detach `new_pid` from `GameState.noble_visits`, `GameState.guests_state`,
    and any standing `noble_travel` invite."""
    detached_loc = None
    try:
        from db import noble_travel
        inv = noble_travel.pending_invite()
        if inv and inv.get("leader") == new_pid:
            noble_travel.clear_invite()
    except Exception:
        pass

    # 1. GameState.noble_visits
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        raw = row[0] if row else ""
        visits = json.loads(raw) if raw else []
    except Exception:
        visits = []
    if isinstance(visits, list) and visits:
        v_changed = False
        v_keep = []
        for v in visits:
            if not isinstance(v, dict):
                continue
            dest = v.get("dest")
            home = v.get("home")
            if v.get("leader") == new_pid:
                v_changed = True
                if dest and not detached_loc:
                    detached_loc = dest
                beds = dict(v.get("beds") or {})
                if new_pid not in beds and "prev_sleep_room" in v:
                    beds[new_pid] = v.get("prev_sleep_room")
                if dest and dest != home:
                    try:
                        from db import knights
                        knights._strip_from_room_owners(conn, dest, new_pid)
                    except Exception:
                        pass
                if new_pid in beds:
                    _rebed_edge_only(conn, new_pid, beds[new_pid])
                for scid, sloc in (v.get("home_locs") or {}).items():
                    if scid != new_pid and sloc:
                        _place_edge_only(conn, scid, sloc)
                for scid, sbed in beds.items():
                    if scid != new_pid:
                        if dest and dest != home:
                            try:
                                from db import knights
                                knights._strip_from_room_owners(conn, dest, scid)
                            except Exception:
                                pass
                        _rebed_edge_only(conn, scid, sbed)
                continue

            in_v = False
            for key in ("companions", "guards", "knights"):
                lst = v.get(key)
                if lst and new_pid in lst:
                    v[key] = [x for x in lst if x != new_pid]
                    in_v = True
            if (v.get("home_locs") or {}).pop(new_pid, None) is not None:
                in_v = True
            bed = (v.get("beds") or {}).pop(new_pid, None)
            if bed is not None:
                in_v = True
                if dest and dest != home:
                    try:
                        from db import knights
                        knights._strip_from_room_owners(conn, dest, new_pid)
                    except Exception:
                        pass
                _rebed_edge_only(conn, new_pid, bed)
            if in_v:
                v_changed = True
                if dest and not detached_loc:
                    detached_loc = dest
            v_keep.append(v)

        if v_changed:
            conn.execute("MATCH (g:GameState) SET g.noble_visits = $v",
                         {"v": json.dumps(v_keep)})

    # 2. GameState.guests_state (db/guests.py)
    try:
        from db import guests
        st = guests.load_state(conn)
        g_changed = False
        for e in st.get("entries") or []:
            if e.get("guest_cid") == new_pid and e.get("state") in (
                "invited", "en_route", "arrived", "departing"
            ):
                if e.get("state") in ("arrived", "departing") and e.get("seat_id"):
                    if not detached_loc:
                        detached_loc = e.get("seat_id")
                e["state"] = "departed"
                g_changed = True
        if g_changed:
            guests.save_state(conn, st)
    except Exception:
        pass

    return detached_loc


def _seat_fort_of(conn, pid):
    """Resolve `pid`'s primary seat Fortification id."""
    if not pid:
        return None
    try:
        from player_api import primary_seat
        _tid, county_loc = primary_seat(conn, pid)
        if county_loc:
            row = _one(
                conn,
                "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                {"cid": county_loc},
            )
            if row and row[0]:
                return row[0]
    except Exception:
        pass
    try:
        from db import knights
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"p": pid},
        )
        tier_rank = {"Empire": 5, "Kingdom": 4, "Duchy": 3, "County": 2, "Barony": 1}
        rows.sort(key=lambda r: (-tier_rank.get(r[1], 0), str(r[0])))
        for tid, _tier in rows:
            fid = knights.seat_fort_of(conn, tid, holder_cid=pid)
            if fid:
                return fid
        fids = sorted(knights.player_fort_ids(conn))
        if fids:
            return fids[0]
    except Exception:
        pass
    return None


def _ancestry_ids(conn, node_id, max_hops=8):
    """CONTAINS chain leaf->root including `node_id` itself."""
    chain = []
    seen = set()
    cur = node_id
    while cur and cur not in seen and len(chain) < max_hops:
        seen.add(cur)
        chain.append(cur)
        row = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        cur = row[0] if row else None
    return chain


def _pick_seat_room(conn, seat_fort, new_pid):
    """Pick a Room in `seat_fort` for `new_pid`: the lord's bedchamber if he now
    owns it, else the great hall / entrance room (never a Structure id)."""
    import move_engine

    rows = _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, r.name, r.blob, s.id ORDER BY r.id",
        {"fid": seat_fort},
    )
    sleep_row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
        {"id": new_pid},
    )
    sleep_rid = sleep_row[0] if sleep_row else None

    owned_bedchambers = []
    owned_rooms = []
    great_halls = []
    keep_ids = []

    for rid, rname, blob_s, sid in rows:
        if sid and sid not in keep_ids:
            keep_ids.append(sid)
        try:
            blob = json.loads(blob_s) if blob_s else {}
        except (TypeError, ValueError):
            blob = {}
        if not isinstance(blob, dict):
            blob = {}
        role = str(blob.get("room_role") or "").lower()
        pkey = str(blob.get("plan_key") or "").lower()
        nm = str(rname or "").lower()
        owners = blob.get("owner_cids") or []

        if new_pid in owners:
            owned_rooms.append(rid)
            if (
                rid == sleep_rid
                or role in ("lord_chamber", "bedchamber", "solar", "family_chamber")
                or pkey in ("lord_chamber", "bedchamber", "solar", "family_chamber")
                or "bedchamber" in nm
                or "chamber" in nm
            ):
                owned_bedchambers.append(rid)

        if role == "great_hall" or pkey == "great_hall" or "great hall" in nm:
            great_halls.append(rid)

    if owned_bedchambers:
        if sleep_rid in owned_bedchambers:
            return sleep_rid
        return owned_bedchambers[0]
    if owned_rooms:
        if sleep_rid in owned_rooms:
            return sleep_rid
        return owned_rooms[0]
    if great_halls:
        return great_halls[0]

    for sid in keep_ids:
        try:
            if move_engine._conn is None:
                move_engine._conn = conn
            ent = move_engine.entrance_room_of(sid)
            if ent:
                return ent
        except Exception:
            pass

    if rows:
        return rows[0][0]
    return None


def place_player_headless(conn, new_pid, node_id, locations=None, reason="succession"):
    """THE shared placer (sally port S1b): `move_engine.place_player` with the guard that lets it run without
    `configure` (probes, replay, the daily pass). Both stores and any caller-supplied `locations` dict stay in sync.
    Swaps `move_engine._conn` when handed another conn: the live daily pass must pass THE conn."""
    import move_engine

    prior = (move_engine._conn, move_engine._get_locations, move_engine._pid_cache) \
        if move_engine._conn is not None and move_engine._conn is not conn else None
    if move_engine._conn is not conn:
        move_engine._conn = conn
    if move_engine._get_locations is None:
        fallback = locations if isinstance(locations, dict) else {}
        move_engine._get_locations = lambda: fallback
    try:
        move_engine.forget_player()
        move_engine._pid_cache = new_pid
        placed = move_engine.place_player(node_id, clear_pose=True, reason=reason)
        if isinstance(locations, dict):
            locations[new_pid] = placed
        return placed
    finally:
        if prior is not None:   # another conn was configured: hand it back, never leave a stale handle
            move_engine._conn, move_engine._get_locations, move_engine._pid_cache = prior
            move_engine._ward[0] = None


_place_player_at = place_player_headless   # the old name, kept for its callers


def _non_structure_start_node(conn, cur_loc):
    """Resolve `cur_loc` (which for an NPC may be a Structure id or camp room)
    to a valid player starting node (a Room or outdoor Fortification /
    Settlement / Village node — NEVER a Structure)."""
    # the camp, the riding column and the ship's deck are no places (take-ship F10)
    if not cur_loc or cur_loc in TRAVEL_NON_PLACES:
        return None
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur_loc})
    if not row:
        return None
    ltype = row[0]

    # Walk up CONTAINS to see if cur_loc is inside a Fortification.
    chain_ids = _ancestry_ids(conn, cur_loc)
    fort_id = None
    for cid in chain_ids:
        r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cid})
        if r and r[0] == "Fortification":
            fort_id = cid
            break

    if fort_id:
        # Use the fort's courtyard room if one exists, else the Fortification node.
        c_rows = _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' "
            "RETURN r.id, r.blob ORDER BY r.id",
            {"fid": fort_id},
        )
        planned, roled = [], []
        for rid, blob_s in c_rows:
            try:
                b = json.loads(blob_s or "{}")
            except (TypeError, ValueError):
                b = {}
            if not isinstance(b, dict):
                b = {}
            if b.get("plan_key") == "courtyard":
                planned.append(rid)
            elif b.get("room_role") == "courtyard":
                roled.append(rid)
        if planned:
            return planned[0]
        if roled:
            return roled[0]
        if ltype == "Room":
            return cur_loc
        return fort_id

    if ltype == "Structure":
        # Never place the player on a Structure id: step out to its parent
        # Settlement/Village/Fortification, or into its entrance Room.
        for cid in chain_ids[1:]:
            r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cid})
            if r and r[0] in ("Settlement", "Village", "Fortification"):
                return cid
        r_room = _one(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"sid": cur_loc},
        )
        if r_room:
            return r_room[0]
        return None

    return cur_loc


def _ensure_travel_wired(conn, locations=None):
    import move_engine
    import player_api
    import tick_engine
    import travel_api

    if move_engine._conn is not conn:
        move_engine._conn = conn
    if move_engine._get_locations is None:
        fallback = locations if isinstance(locations, dict) else {}
        move_engine._get_locations = lambda: fallback
    if player_api._conn is not conn:
        player_api._conn = conn
        player_api._reader = None
    if tick_engine._conn is not conn:
        tick_engine._conn = conn
    if travel_api._conn is not conn:
        travel_api._conn = conn
    if travel_api._engine is None:
        try:
            from db import diplomacy
            travel_api._engine = diplomacy._route_engine(conn)
        except Exception:
            pass


def bring_home(conn, new_pid, *, locations=None, old_pid=None) -> dict:
    """Bring `new_pid` home upon succession (spec interface):
    - Converts the dead man's road party to `npc_return` (or drops if empty).
    - Clears the dead man's `pending_trip`, ride summons, and `last_trip`.
    - Prisoner (`dungeon.edge_of`) -> `{"stay": "prisoner"}` and nothing else.
    - Detaches `new_pid` from `HostNode`, NPC journeys, and guest stays.
    - At the seat's fort -> places him in a `Room` (bedchamber if he owns it,
      else great hall / entrance).
    - Elsewhere -> starts a player journey home to the seat via `travel_api`.
    """
    import travel_api

    # 1e. Convert the dead man's road party first.
    convert_dead_party(conn, old_pid=old_pid, new_pid=new_pid)

    # 1f. Clear the dead man's pending trip, ride summons, and last_trip.
    travel_api.clear_dead_player_travel(conn, keep=(new_pid,))

    # 1a. Prisoner stays where he is (a regent rules).
    if dungeon.edge_of(conn, new_pid):
        _detached_locs.pop(new_pid, None)
        return {"stay": "prisoner"}

    seat_fort = _seat_fort_of(conn, new_pid)

    # 1b. Detach him from what held him as an NPC.
    from_dead_party_loc = _detached_locs.pop(new_pid, None)
    by_sea = new_pid in _detached_by_sea
    _detached_by_sea.discard(new_pid)
    host_loc = _detach_host(conn, new_pid)
    npc_j_loc = _detach_npc_journeys(conn, new_pid, seat_fort=seat_fort)
    guest_loc = _detach_guest_stays(conn, new_pid)

    detached_loc = from_dead_party_loc or host_loc or npc_j_loc or guest_loc

    loc_row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": new_pid},
    )
    db_loc = loc_row[0] if loc_row else None
    dict_loc = locations.get(new_pid) if isinstance(locations, dict) else None
    cur_loc = detached_loc or db_loc or dict_loc

    # Check whether `new_pid` is already at the seat's fort.
    at_seat = False
    if seat_fort:
        try:
            from db.roster import fort_tree_ids
            seat_tree = set(fort_tree_ids(conn, seat_fort))
        except Exception:
            seat_tree = {seat_fort}
        if not cur_loc:
            at_seat = True
        else:
            chain_ids = _ancestry_ids(conn, cur_loc)
            if cur_loc in seat_tree or seat_fort in chain_ids:
                at_seat = True
    else:
        at_seat = True

    # 1c. At the seat's fort -> place him in a Room.
    if at_seat and seat_fort:
        room_id = _pick_seat_room(conn, seat_fort, new_pid)
        if room_id:
            placed = _place_player_at(conn, new_pid, room_id,
                                      locations=locations, reason="succession")
            return {
                "at_seat": True,
                "room_id": placed,
                "node_id": placed,
                "seat_fort": seat_fort,
            }

    # 1d. Elsewhere -> start a PLAYER journey from where he is to the seat.
    _ensure_travel_wired(conn, locations=locations)
    start_node = _non_structure_start_node(conn, cur_loc)
    if start_node:
        _place_player_at(conn, new_pid, start_node,
                         locations=locations, reason="succession_away")

    if seat_fort:
        from db.travel_model import provisions_cost
        gold_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gold",
                        {"id": new_pid})
        gold = int((gold_row[0] if gold_row else 0) or 0)
        prov_days = 0
        for d in (4, 3, 2, 1, 0):
            if provisions_cost(d, 1, at_seat=False) <= max(0, gold):
                prov_days = d
                break

        try:
            plan_body = travel_api.PlanBody(
                target_id=seat_fort,
                mode="horse",
                guards=0,
                companions=[],
                knights=[],
                provision_days=prov_days,
                depart="asap",
            )
            confirm_res = travel_api.plan_confirm(plan_body)
            pending = travel_api._load_pending()
            if pending and pending.get("muster", {}).get("node"):
                muster_node = pending["muster"]["node"]
                _place_player_at(conn, new_pid, muster_node,
                                 locations=locations, reason="succession_muster")
            out = travel_api.travel_set_out()
            return {
                "at_seat": False,
                "riding": True,
                "trip_id": out.get("trip_id") or confirm_res.get("trip_id"),
                "journey": out.get("journey"),
                "seat_fort": seat_fort,
            }
        except Exception as exc:
            detail = getattr(exc, "detail", None)
            reason_code = detail.get("reason") if isinstance(detail, dict) else None
            if reason_code == "trivial" and seat_fort:
                room_id = _pick_seat_room(conn, seat_fort, new_pid)
                if room_id:
                    placed = _place_player_at(conn, new_pid, room_id,
                                              locations=locations,
                                              reason="succession_trivial")
                    return {
                        "at_seat": True,
                        "room_id": placed,
                        "node_id": placed,
                        "seat_fort": seat_fort,
                    }
            print(f"[heir_travel] ride home fallback for {new_pid}: {exc}")
            if by_sea and start_node:
                # HE WAS BROUGHT ASHORE FROM A SHIP and no road joins that port to the seat (the
                # planner found none: the seat is across the water): he is NOT sent riding a horse
                # over the sea, and he is not parked in some building's room either. He stands at
                # the port, the voyage over; the lord goes on from there by whatever road or ship
                # he finds (take ship from its Docks) - the choice made here, F10.
                return {
                    "at_seat": False,
                    "riding": False,
                    "room_id": start_node,
                    "node_id": start_node,
                    "seat_fort": seat_fort,
                    "stranded_at_port": True,
                }

    # Fallback if no route could be started: ensure he stands in a Room at his
    # current location (or at the seat's room if none exists here).
    if cur_loc:
        chain_ids = _ancestry_ids(conn, cur_loc)
        cur_fort = None
        for cid in chain_ids:
            r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cid})
            if r and r[0] == "Fortification":
                cur_fort = cid
                break
        if cur_fort:
            room_id = _pick_seat_room(conn, cur_fort, new_pid)
            if room_id:
                placed = _place_player_at(conn, new_pid, room_id,
                                          locations=locations,
                                          reason="succession_away_room")
                return {
                    "at_seat": False,
                    "riding": False,
                    "room_id": placed,
                    "node_id": placed,
                    "seat_fort": seat_fort,
                }
        for cid in chain_ids:
            r_rm = _one(
                conn,
                "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
                {"id": cid},
            )
            if not r_rm:
                r_rm = _one(
                    conn,
                    "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode) "
                    "WHERE s.type = 'Structure' AND r.type = 'Room' "
                    "RETURN r.id ORDER BY r.id LIMIT 1",
                    {"id": cid},
                )
            if r_rm and r_rm[0]:
                placed = _place_player_at(conn, new_pid, r_rm[0],
                                          locations=locations,
                                          reason="succession_away_room")
                return {
                    "at_seat": False,
                    "riding": False,
                    "room_id": placed,
                    "node_id": placed,
                    "seat_fort": seat_fort,
                }
    if seat_fort:
        room_id = _pick_seat_room(conn, seat_fort, new_pid)
        if room_id:
            placed = _place_player_at(conn, new_pid, room_id,
                                      locations=locations,
                                      reason="succession_fallback")
            return {
                "at_seat": True,
                "room_id": placed,
                "node_id": placed,
                "seat_fort": seat_fort,
            }
    return {"at_seat": False, "riding": False, "seat_fort": seat_fort}
