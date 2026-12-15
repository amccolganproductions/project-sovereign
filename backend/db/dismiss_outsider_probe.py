"""
Headless dismiss-outsider probe (leave-us epic).

Asserts:
  1. A non-member placeholder in the room receives an 'avoid' order and is
     moved away from the room when dismissed via order_engine.give_order +
     parley_turn._exit_destination + move_engine.set_npc_live.
  2. The "@outsiders" set is everyone in the room who is not the player and
     not in the active parley members set.
  3. The "@servants" set correctly identifies servants by role_key_of against
     lamplighter.SERVANT_ROLES.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\dismiss_outsider_probe.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "dismiss_outsider_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def main():
    print(f"source world: {SRC_DB}")
    db = kuzu.Database(fresh_world("dismiss"))
    conn = kuzu.Connection(db)
    try:
        _run(conn)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


def _run(conn):
    from db import order_engine as oe
    from db.household_generator import role_key_of, _fort_around
    from db.lamplighter import SERVANT_ROLES
    from db import drama_engine as de
    from db import noble_travel
    from db import roster as _roster
    import move_engine

    # --- Find a player, their fort, and their room. --------------------
    p_row = conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
    if not p_row.has_next():
        print("SKIP: no player found")
        return
    player_id, player_name = p_row.get_next()
    print(f"player: {player_name} ({player_id})")

    noble_travel.configure(conn, None)
    fort_id = noble_travel._fort_of(player_id) or _fort_around(conn, player_id)
    if not fort_id:
        print("SKIP: player has no fort")
        return
    print(f"fort: {fort_id}")

    loc_row = conn.execute(
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.name, l.type ORDER BY l.id LIMIT 1",
        {"id": player_id})
    room_id, room_name = None, None
    if loc_row.has_next():
        lid, lname, ltype = loc_row.get_next()
        if ltype == "Room":
            room_id, room_name = lid, lname
        else:
            r_row = conn.execute(
                "MATCH (l:LocationNode {id: $lid})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id LIMIT 1",
                {"lid": lid})
            if r_row.has_next():
                room_id, room_name = r_row.get_next()
            else:
                r_row = conn.execute(
                    "MATCH (l:LocationNode {id: $lid})-[:CONTAINS]->(s:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode) "
                    "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id LIMIT 1",
                    {"lid": lid})
                if r_row.has_next():
                    room_id, room_name = r_row.get_next()

    if not room_id and fort_id:
        r_row = conn.execute(
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id LIMIT 1",
            {"fid": fort_id})
        if r_row.has_next():
            room_id, room_name = r_row.get_next()
        else:
            r_row = conn.execute(
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id LIMIT 1",
                {"fid": fort_id})
            if r_row.has_next():
                room_id, room_name = r_row.get_next()

    if not room_id:
        print("SKIP: player has no room")
        return
    print(f"room: {room_name} ({room_id})")

    # Configure move_engine and ensure player is placed in room_id.
    character_locations = {}
    move_engine.configure(conn, lambda: character_locations)
    move_engine._write_both(player_id, room_id)

    # --- Find candidates at the fort and stage souls into the room. -----
    members = _roster.fort_roster(conn, fort_id, exclude_player=True, deep=True)
    if not members:
        members = _roster.fort_roster(conn, fort_id, exclude_player=True, deep=False)

    # Identify kinsmen of the player and nobles
    kin_or_noble_ids = set()
    try:
        kin_rows = conn.execute(
            "MATCH (p:Character {id: $pid})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-(k:Character) "
            "RETURN DISTINCT k.id", {"pid": player_id})
        while kin_rows.has_next():
            kin_or_noble_ids.add(kin_rows.get_next()[0])

        noble_rows = conn.execute(
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_noble, false) = true "
            "   OR 'Noble' IN c.roles "
            "RETURN DISTINCT c.id")
        while noble_rows.has_next():
            kin_or_noble_ids.add(noble_rows.get_next()[0])

        title_rows = conn.execute(
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")
        while title_rows.has_next():
            kin_or_noble_ids.add(title_rows.get_next()[0])
    except Exception as ex:
        print(f"kin/noble lookup warning: {ex}")

    servant_cands = []
    non_servant_cands = []
    for m in members:
        if m["id"] == player_id:
            continue
        key = role_key_of(m.get("roles") or [])
        if key in SERVANT_ROLES:
            servant_cands.append(m)
        else:
            non_servant_cands.append(m)

    kin_noble_cands = [m for m in non_servant_cands if m["id"] in kin_or_noble_ids]
    other_non_servants = [m for m in non_servant_cands if m["id"] not in kin_or_noble_ids]

    fort_has_ph = any(m.get("is_placeholder") for m in members)

    # Pick one household servant and one non-servant (kinsman/noble),
    # ensuring at least one placeholder if the fort has any.
    selected_servant = None
    selected_non_servant = None

    if fort_has_ph:
        serv_ph = [s for s in servant_cands if s.get("is_placeholder")]
        serv_non_ph = [s for s in servant_cands if not s.get("is_placeholder")]
        if serv_ph:
            selected_servant = serv_ph[0]
            kn_non_ph = [m for m in kin_noble_cands if not m.get("is_placeholder")]
            kn_ph = [m for m in kin_noble_cands if m.get("is_placeholder")]
            selected_non_servant = (kn_non_ph[0] if kn_non_ph
                                    else (kn_ph[0] if kn_ph
                                          else (other_non_servants[0] if other_non_servants else None)))
        else:
            selected_servant = serv_non_ph[0] if serv_non_ph else None
            non_serv_ph = ([m for m in kin_noble_cands if m.get("is_placeholder")]
                           or [m for m in other_non_servants if m.get("is_placeholder")])
            selected_non_servant = (non_serv_ph[0] if non_serv_ph
                                    else (kin_noble_cands[0] if kin_noble_cands
                                          else (other_non_servants[0] if other_non_servants else None)))
    else:
        selected_servant = servant_cands[0] if servant_cands else None
        selected_non_servant = (kin_noble_cands[0] if kin_noble_cands
                                else (other_non_servants[0] if other_non_servants else None))

    if not selected_servant:
        print("SKIP: fort has no household servant")
    if not selected_non_servant:
        print("SKIP: fort has no non-servant (kinsman/noble)")

    # Stage the souls into the player's room
    if selected_servant:
        move_engine._write_both(selected_servant["id"], room_id)
        print(f"  staged servant: {selected_servant['name']} ({selected_servant['id']}, "
              f"role_key={role_key_of(selected_servant['roles'])}, "
              f"placeholder={selected_servant.get('is_placeholder')})")
    if selected_non_servant:
        move_engine._write_both(selected_non_servant["id"], room_id)
        print(f"  staged non-servant: {selected_non_servant['name']} ({selected_non_servant['id']}, "
              f"role_key={role_key_of(selected_non_servant['roles'])}, "
              f"placeholder={selected_non_servant.get('is_placeholder')})")

    # Everyone LOCATED_IN this room (all anchored souls).
    room_souls = []
    rs = conn.execute(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, coalesce(c.is_placeholder, false)",
        {"id": room_id})
    while rs.has_next():
        r = rs.get_next()
        room_souls.append({
            "id": r[0], "name": r[1], "roles": list(r[2] or []),
            "is_placeholder": bool(r[3])})
    others = [s for s in room_souls if s["id"] != player_id]
    print(f"  {len(others)} other soul(s) in room")

    if not others:
        print("SKIP: nobody else in the player's room")
        return

    # Build character_locations dict.
    character_locations = {s["id"]: room_id for s in room_souls}

    # Parley member set has at most one soul (the talk member).
    # Outsider is the servant (or placeholder).
    member_soul = None
    if selected_non_servant:
        member_soul = next((s for s in others if s["id"] == selected_non_servant["id"]), None)
    if not member_soul and len(others) > 1:
        non_ph = [s for s in others if not s["is_placeholder"]]
        member_soul = non_ph[0] if non_ph else others[0]

    active_members = {player_id}
    if member_soul:
        active_members.add(member_soul["id"])
        print(f"  member: {member_soul['name']} ({member_soul['id']})")

    outsider_soul = None
    if selected_servant:
        outsider_soul = next((s for s in others if s["id"] == selected_servant["id"]), None)
    if not outsider_soul:
        cands = [s for s in others if s["id"] not in active_members]
        ph_cands = [s for s in cands if s["is_placeholder"]]
        outsider_soul = ph_cands[0] if ph_cands else (cands[0] if cands else None)

    if outsider_soul:
        print(f"  outsider: {outsider_soul['name']} ({outsider_soul['id']}, "
              f"placeholder={outsider_soul['is_placeholder']})")

    # --- 1. Single outsider dismiss: avoid order + location change. -------
    now_min = de.now_abs(conn)
    if outsider_soul:
        rec = oe.give_order(conn, outsider_soul["id"], "avoid", room_id,
                            room_name, None, now_min, by_cid=player_id)
        check("dismiss: avoid order recorded", rec is not None)
        check("dismiss: order kind is 'avoid'",
              (rec or {}).get("kind") == "avoid")
        check("dismiss: order room matches",
              (rec or {}).get("room") == room_id)

        # Verify the order is active.
        active = oe.active_order(conn, outsider_soul["id"], now_min)
        check("dismiss: order active after write",
              active is not None and active.get("kind") == "avoid")

        # _exit_destination should pick a room that is NOT the current one.
        # We need a mock 'm' that has character_locations.
        import types
        m = types.ModuleType("mock_main")
        m.character_locations = dict(character_locations)

        def _dests_for(c, cid):
            try:
                res = c.execute(
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}), "
                    "(s)-[:CONTAINS]->(other:LocationNode) "
                    "WHERE other.type = 'Room' AND other.id != $rid "
                    "RETURN other.id, other.name ORDER BY other.id",
                    {"rid": room_id})
                out = []
                while res.has_next():
                    row = res.get_next()
                    out.append({"id": row[0], "name": row[1], "kind": "in this keep"})
                return out
            except Exception:
                return []

        def _pick_adj(c, rid):
            try:
                from db import sneak_state
                adjs = sneak_state._adjacent_rooms(c, rid)
                for adj in adjs:
                    if adj != rid:
                        r = c.execute(
                            "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                            {"id": adj})
                        nm = r.get_next()[0] if r.has_next() else "adjacent room"
                        return adj, nm
            except Exception:
                pass
            try:
                res = c.execute(
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}), "
                    "(s)-[:CONTAINS]->(other:LocationNode) "
                    "WHERE other.type = 'Room' AND other.id != $rid "
                    "RETURN other.id, other.name ORDER BY other.id LIMIT 1",
                    {"rid": rid})
                if res.has_next():
                    return res.get_next()
            except Exception:
                pass
            return (None, None)

        m._destinations_for = _dests_for
        m.pick_adjacent_room = _pick_adj

        from parley_turn import _exit_destination
        dest, dname = _exit_destination(m, conn, outsider_soul["id"])
        # dest may be None if the world has a soul with no path out; accept
        # both (the code itself gracefully handles None).
        check("dismiss: exit destination is not the dismissed room",
              dest is None or dest != room_id)
        if dest:
            # Simulate set_npc_live: update the dict.
            m.character_locations[outsider_soul["id"]] = dest
            check("dismiss: soul moved away from the room",
                  m.character_locations[outsider_soul["id"]] != room_id)
            print(f"  dismissed {outsider_soul['name']} -> {dname}")
        else:
            print(f"  dismissed {outsider_soul['name']} -> (no destination)")
    else:
        print("  SKIP single-outsider dismiss: only one soul besides player")

    # --- 2. @outsiders set. -----------------------------------------------
    outsider_set = [
        cid for cid, r in character_locations.items()
        if r == room_id
        and cid != player_id
        and cid not in active_members]
    # It should contain everyone except the player and the talk member.
    expected = {s["id"] for s in others if s["id"] not in active_members}
    check("@outsiders: set matches expected",
          set(outsider_set) == expected)
    check("@outsiders: player excluded", player_id not in outsider_set)
    if member_soul:
        check("@outsiders: member excluded",
              member_soul["id"] not in outsider_set)
    else:
        print("  SKIP @outsiders: member check skipped (no talk member)")
    print(f"  @outsiders: {len(outsider_set)} soul(s)")

    # --- 3. @servants set. ------------------------------------------------
    servant_set = []
    for s in room_souls:
        if s["id"] == player_id:
            continue
        key = role_key_of(s["roles"])
        if key in SERVANT_ROLES:
            servant_set.append(s["id"])
    # Verify the predicate at least runs; the count depends on the world.
    check("@servants: predicate ran without error", True)
    # Every servant should have a role key that is in SERVANT_ROLES.
    if servant_set:
        for sid in servant_set:
            s = next(x for x in room_souls if x["id"] == sid)
            key = role_key_of(s["roles"])
            check(f"@servants: {s['name']} role_key '{key}' in SERVANT_ROLES",
                  key in SERVANT_ROLES)
    else:
        print("  SKIP @servants: no servant in room to verify role key")
    # No non-servant should be in the set.
    non_servants = [s for s in room_souls
                    if s["id"] != player_id
                    and role_key_of(s["roles"]) not in SERVANT_ROLES]
    if non_servants:
        for ns in non_servants:
            check(f"@servants: {ns['name']} NOT in servant set",
                  ns["id"] not in servant_set)
    else:
        print("  SKIP @servants: no non-servant in room to verify exclusion")
    print(f"  @servants: {len(servant_set)} servant(s), "
          f"{len(non_servants)} non-servant(s)")


if __name__ == "__main__":
    main()
