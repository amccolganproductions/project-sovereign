"""Ride-home offline probe (RH1..RH6).

Verifies that a soul of the lord's travelling company left behind in a town can
ride home alone (or settle at once when the road is short/unroutable), is
dropped from GameState.last_trip, and settles into her home Structure anchor
and bed room on arrival:
  RH1  home_place_of is the castle for a castle companion; '' for a soul with
       no bed.
  RH2  can_send_home is False (with a reason) for: the player; a dead soul; a
       soul at home in her own castle; a soul already on a journey; a soul the
       law holds (gaoled_until_day > 0, restored after).
  RH3  a companion standing in a town with the lord (anchor in the town, bed at
       the castle, in last_trip): send_home is ok. If mode is 'ride': a journey
       row of kind KIND exists for her in tick_engine._load_journeys() with
       from the town and to her castle, and schedule_model._journey_of(conn,
       cid) finds it. If mode is 'at_once': her anchor is the Structure that
       holds her bed and her live position is her bed's room. Either way she is
       no longer in last_trip_company(conn)'s set, and the other company
       members still are.
  RH4  a second send_home for the same soul changes nothing and answers ok
       False (already on the road, or already home).
  RH5  on_arrival for her journey row (taken from RH3, or built with char_id,
       to, kind when RH3 went 'at_once'; first placing her anchor and live
       position on the bare castle node as arrive_party would): afterwards her
       LOCATED_IN anchor is the Structure that holds her bed (not the bare
       castle node) and her live position is her bed's room.
  RH6  drop_from_last_trip leaves trip_id, from, to and mode unchanged, returns
       0 for ids not in it, and writes nothing when last_trip is empty.

Run:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe ride_home_probe
"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
ROOT = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)

# The runner (run_probes.py) hands every probe a pristine copy of the testbed
# world in SOVEREIGN_WORLD_DIR and deletes it afterwards. (The builder's first
# draft found and copied the ACTIVE world by itself: never do that.)
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import journey_runtime, ride_home, roster, schedule_model  # noqa: E402

conn = main.conn
locs = main.character_locations

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {label}" + (f" -- {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {label}" + (f" -- {detail}" if detail else ""))


def _rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(q, p=None):
    r = _rows(q, p)
    return r[0] if r else None


def _anchor_of(cid):
    r = _one(
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    return r[0] if r else None


def _raw_last_trip():
    r = _one("MATCH (g:GameState) RETURN g.last_trip")
    return r[0] if r else None


try:
    print("\n--- Setup: locate player, home castle, household company, and town ---")
    pid = move_engine.player_id()
    p_start = _anchor_of(pid)
    castle_id = journey_runtime._fort_above(conn, p_start)
    if not castle_id:
        r = _one(
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
            "-[:CAPITAL_LOCATION]->(f:LocationNode) "
            "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
            {"p": pid},
        )
        castle_id = r[0] if r else None
    assert pid and castle_id, f"missing player ({pid}) or castle ({castle_id})"

    roster.fort_roster(conn, castle_id, deep=True)
    if not _rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
        {"f": castle_id},
    ):
        from db import generate_on_demand

        generate_on_demand.ensure_fortification_structures(conn, castle_id)
        generate_on_demand.assign_castle_rooms(conn, castle_id)

    bedded = _rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
        "AND coalesce(c.gaoled_until_day, 0) <= 0 "
        "AND coalesce(c.stocks_until_min, 0) <= 0 "
        "RETURN DISTINCT c.id, c.name, c.roles, s.id, r.id ORDER BY c.id",
        {"f": castle_id, "p": pid},
    )
    assert len(bedded) >= 2, f"expected >=2 bedded castle souls, found {len(bedded)}"

    comp_cid, comp_name, _comp_roles, comp_home_struct, comp_bed_room = bedded[0]
    guard_cid, guard_name, _guard_roles, guard_home_struct, guard_bed_room = bedded[1]
    extra_cid = bedded[2][0] if len(bedded) >= 3 else bedded[1][0]

    # Ensure comp_cid starts at home in her castle before the trip to town.
    move_engine.place_npc(comp_cid, comp_bed_room, anchor_id=comp_home_struct)
    move_engine.place_npc(guard_cid, guard_bed_room, anchor_id=guard_home_struct)

    castle_xy = _one(
        "MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y", {"f": castle_id}
    )
    cx, cy = (castle_xy[0] or 0.0, castle_xy[1] or 0.0) if castle_xy else (0.0, 0.0)
    towns = _rows(
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id, s.name, s.x, s.y ORDER BY s.id"
    )
    assert towns, "no Settlement/Village found in world"
    towns.sort(
        key=lambda r: ((r[2] or 0.0) - cx) ** 2 + ((r[3] or 0.0) - cy) ** 2,
        reverse=True,
    )
    town_id, town_name = towns[0][0], towns[0][1]
    print(
        f"  castle={castle_id}, companion={comp_cid} ({comp_name}, "
        f"struct={comp_home_struct}, bed={comp_bed_room}), "
        f"guard={guard_cid} ({guard_name}), town={town_id} ({town_name})"
    )

    # ------------------------------------------------------------------
    # RH1: home_place_of is the castle for a castle companion; '' for a soul
    # with no bed.
    # ------------------------------------------------------------------
    print("\n--- RH1: home_place_of ---")
    hp_comp = ride_home.home_place_of(conn, comp_cid)

    all_cids = [
        r[0]
        for r in _rows(
            "MATCH (c:Character) WHERE c.id <> $c RETURN c.id ORDER BY c.id",
            {"c": comp_cid},
        )
    ]
    bedded_cids = {
        r[0]
        for r in _rows("MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode) RETURN c.id")
    }
    bedless_cids = [c for c in all_cids if c not in bedded_cids]
    restored_bed = None
    if bedless_cids:
        bedless_cid = bedless_cids[0]
    else:
        bedless_cid = guard_cid
        restored_bed = guard_bed_room
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
            {"id": bedless_cid},
        )
    try:
        hp_bedless = ride_home.home_place_of(conn, bedless_cid)
    finally:
        if restored_bed is not None:
            conn.execute(
                "MATCH (c:Character {id: $id}), (r:LocationNode {id: $r}) "
                "CREATE (c)-[:SLEEPS_AT]->(r)",
                {"id": bedless_cid, "r": restored_bed},
            )

    # (review 2026-11-10) With no bed her home is asked of her home_id (a
    # fallback only): the place above it, or '' when she has none.
    _hid = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                {"id": bedless_cid})
    _hid = (_hid[0] or "") if _hid else ""
    exp_bedless = (journey_runtime._place_above(conn, _hid) or "") if _hid else ""
    check(
        "RH1",
        hp_comp == castle_id and hp_bedless == exp_bedless,
        f"companion home={hp_comp!r} (expected {castle_id!r}), "
        f"bedless ({bedless_cid}) home={hp_bedless!r}",
    )

    # ------------------------------------------------------------------
    # RH2: can_send_home is False (with a reason) for: the player; a dead soul;
    # a soul at home in her own castle; a soul already on a journey; a soul the
    # law holds (gaoled_until_day > 0, restore it after).
    # ------------------------------------------------------------------
    print("\n--- RH2: can_send_home negative gates ---")
    ok_plr, why_plr = ride_home.can_send_home(conn, pid)
    ok_home, why_home = ride_home.can_send_home(conn, comp_cid)

    dead_row = _one(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
        "RETURN c.id ORDER BY c.id LIMIT 1"
    )
    temp_dead_cid = None
    if dead_row:
        dead_cid = dead_row[0]
    else:
        dead_cid = extra_cid
        temp_dead_cid = dead_cid
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_cid}
        )
    try:
        ok_dead, why_dead = ride_home.can_send_home(conn, dead_cid)
    finally:
        if temp_dead_cid is not None:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_dead = false",
                {"id": temp_dead_cid},
            )

    # Now arrive in the town with the lord's party so comp_cid is away from home
    # and only the journey / gaol gates bar her.
    j_to_town = {
        "char_id": pid,
        "char_name": "Player",
        "from": castle_id,
        "to": town_id,
        "is_player": True,
        "v": 2,
        "kind": "party",
        "trip_id": "probe_trip_to_town",
        "mode": "horse",
        "party": {
            "leader": pid,
            "companions": [comp_cid],
            "knights": [],
            "guards": [guard_cid],
        },
    }
    journey_runtime.arrive_party(conn, j_to_town, locs.__setitem__, [])
    tick_engine._player_arrival(j_to_town, [])

    prev_journeys = tick_engine._load_journeys()
    try:
        tick_engine._save_journeys(
            prev_journeys
            + [
                {
                    "char_id": comp_cid,
                    "from": town_id,
                    "to": castle_id,
                    "v": 2,
                    "kind": ride_home.KIND,
                    "party": {"leader": comp_cid, "companions": [], "guards": []},
                }
            ]
        )
        ok_j, why_j = ride_home.can_send_home(conn, comp_cid)
    finally:
        tick_engine._save_journeys(prev_journeys)

    prev_gaol_row = _one(
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.gaoled_until_day, 0)",
        {"id": comp_cid},
    )
    prev_gaol = int(prev_gaol_row[0] or 0) if prev_gaol_row else 0
    try:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 999999",
            {"id": comp_cid},
        )
        ok_gaol, why_gaol = ride_home.can_send_home(conn, comp_cid)
    finally:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d",
            {"id": comp_cid, "d": prev_gaol},
        )

    check(
        "RH2",
        (not ok_plr and bool(why_plr))
        and (not ok_dead and bool(why_dead))
        and (not ok_home and bool(why_home))
        and (not ok_j and bool(why_j))
        and (not ok_gaol and bool(why_gaol)),
        f"player=({ok_plr},{why_plr!r}), dead=({ok_dead},{why_dead!r}), "
        f"at_home=({ok_home},{why_home!r}), on_journey=({ok_j},{why_j!r}), "
        f"gaoled=({ok_gaol},{why_gaol!r})",
    )

    # ------------------------------------------------------------------
    # RH3: send_home for a companion standing in a town with the lord.
    # ------------------------------------------------------------------
    print("\n--- RH3: send_home from town ---")
    lt_to_before, lt_cids_before = journey_runtime.last_trip_company(conn)
    assert comp_cid in lt_cids_before and guard_cid in lt_cids_before, (
        f"expected {comp_cid} and {guard_cid} in last_trip before send_home, "
        f"got {lt_cids_before}"
    )

    res = ride_home.send_home(conn, comp_cid, why="left behind in town")
    mode = res.get("mode")
    _, lt_cids_after = journey_runtime.last_trip_company(conn)

    rh3_mode_ok = False
    rh3_j_row = None
    if mode == "ride":
        loaded = [
            j
            for j in tick_engine._load_journeys()
            if j.get("char_id") == comp_cid and j.get("kind") == ride_home.KIND
        ]
        rh3_j_row = loaded[0] if loaded else None
        j_found = schedule_model._journey_of(conn, comp_cid)
        rh3_mode_ok = (
            rh3_j_row is not None
            and rh3_j_row.get("from") == town_id
            and rh3_j_row.get("to") == castle_id
            and j_found is not None
            and j_found.get("kind") == ride_home.KIND
            and comp_cid not in locs
        )
    elif mode == "at_once":
        rh3_mode_ok = (
            _anchor_of(comp_cid) == comp_home_struct
            and locs.get(comp_cid) == comp_bed_room
        )

    check(
        "RH3",
        bool(res.get("ok"))
        and res.get("to") == castle_id
        and mode in ("ride", "at_once")
        and rh3_mode_ok
        and (comp_cid not in lt_cids_after)
        and (guard_cid in lt_cids_after),
        f"res={res}, mode_ok={rh3_mode_ok}, lt_after={sorted(lt_cids_after)}",
    )

    # ------------------------------------------------------------------
    # RH4: a second send_home for the same soul changes nothing and answers ok
    # False (already on the road, or already home).
    # ------------------------------------------------------------------
    print("\n--- RH4: second send_home is a no-op ---")
    journeys_snap = json.dumps(tick_engine._load_journeys(), sort_keys=True)
    anchor_snap = _anchor_of(comp_cid)
    live_snap = locs.get(comp_cid)
    lt_snap = _raw_last_trip()

    res2 = ride_home.send_home(conn, comp_cid, why="duplicate call")

    journeys_after = json.dumps(tick_engine._load_journeys(), sort_keys=True)
    anchor_after = _anchor_of(comp_cid)
    live_after = locs.get(comp_cid)
    lt_after_raw = _raw_last_trip()

    check(
        "RH4",
        res2.get("ok") is False
        and bool(res2.get("reason"))
        and journeys_after == journeys_snap
        and anchor_after == anchor_snap
        and live_after == live_snap
        and lt_after_raw == lt_snap,
        f"res2={res2}, unchanged={journeys_after == journeys_snap and anchor_after == anchor_snap and live_after == live_snap and lt_after_raw == lt_snap}",
    )

    # ------------------------------------------------------------------
    # RH5: on_arrival for her journey row settles her LOCATED_IN anchor on the
    # Structure that holds her bed and her live position in her bed's room.
    # ------------------------------------------------------------------
    print("\n--- RH5: on_arrival settles anchor on home Structure and live on bed room ---")
    j_arrive = (
        dict(rh3_j_row)
        if rh3_j_row is not None
        else {"char_id": comp_cid, "to": castle_id, "kind": ride_home.KIND}
    )
    tick_engine._save_journeys(
        [j for j in tick_engine._load_journeys() if j.get("char_id") != comp_cid]
    )
    # First put her anchor and live position on the bare castle node as
    # arrive_party would.
    move_engine.place_npc(comp_cid, castle_id, anchor_id=castle_id)
    assert _anchor_of(comp_cid) == castle_id and locs.get(comp_cid) == castle_id

    ride_home.on_arrival(conn, j_arrive)
    arr_anchor = _anchor_of(comp_cid)
    arr_live = locs.get(comp_cid)

    check(
        "RH5",
        arr_anchor == comp_home_struct
        and arr_anchor != castle_id
        and arr_live == comp_bed_room,
        f"anchor={arr_anchor} (expected {comp_home_struct}, not {castle_id}), "
        f"live={arr_live} (expected {comp_bed_room})",
    )

    # ------------------------------------------------------------------
    # RH7 (orchestrator, 2026-11-10): THE RIDE ITSELF. The seat's own town is
    # often under an hour off, so RH3 may only ever take the "at_once" branch.
    # Stand her in a Settlement far from home (farthest first by map distance;
    # one the router cannot reach sends her home at once, so try the next) and
    # require a real journey: a row from that town to her castle, not the
    # lord's, not public, her schedule "On the road"; then land it the way
    # tick_engine does (arrive_party, then ride_home.on_arrival).
    # ------------------------------------------------------------------
    print("\n--- RH7: the ride branch from a far town ---")
    home_xy = _one("MATCH (l:LocationNode {id: $id}) RETURN l.x, l.y", {"id": castle_id})
    hx, hy = (home_xy[0] or 0.0), (home_xy[1] or 0.0)
    far_c = _rows(
        "MATCH (s:LocationNode) WHERE s.type = 'Settlement' AND s.id <> $t "
        "RETURN s.id, s.x, s.y ORDER BY s.id", {"t": town_id})
    far_c.sort(key=lambda r: -(((r[1] or 0.0) - hx) ** 2 + ((r[2] or 0.0) - hy) ** 2))
    far_id, res7, row7 = None, None, None
    for sid7, _x7, _y7 in far_c[:10]:
        move_engine.place_npc(comp_cid, sid7, anchor_id=sid7)
        res7 = ride_home.send_home(conn, comp_cid, why="probe: far town")
        if res7.get("ok") and res7.get("mode") == "ride":
            far_id = sid7
            break
    if far_id:
        row7 = next((j for j in tick_engine._load_journeys()
                     if j.get("char_id") == comp_cid and j.get("kind") == ride_home.KIND), None)
    sched7 = schedule_model.resolve_schedule(conn, comp_cid) if far_id else {}
    check(
        "RH7 from a far town she takes the road: a journey row of her own, and her schedule says so",
        bool(far_id) and row7 is not None
        and row7.get("from") == far_id and row7.get("to") == castle_id
        and not row7.get("is_player") and row7.get("public") is False
        and int(row7.get("minutes_total") or 0) > 60
        and comp_cid not in locs
        and str((sched7 or {}).get("activity") or "").startswith("On the road"),
        f"far={far_id} res={res7} row_keys={sorted(row7)[:6] if row7 else None} sched={sched7}",
    )
    # (review 2026-11-10) While she rides, the load / per-request seeding
    # must not put her back in the street she left (her anchor is still there).
    if row7 is not None:
        main.ensure_character_locations({"id": pid}, [{"id": comp_cid}])
    check(
        "RH7 while she rides, location seeding does not stand her back in the town",
        row7 is not None and comp_cid not in locs,
        f"live={locs.get(comp_cid)}",
    )
    if row7 is not None:
        tick_engine._save_journeys(
            [j for j in tick_engine._load_journeys() if j.get("char_id") != comp_cid])
        journey_runtime.arrive_party(conn, row7, locs.__setitem__, [])
        ride_home.on_arrival(conn, row7)
    check(
        "RH7 landed, she is in her own house and bed, not on the bare castle node",
        row7 is not None and _anchor_of(comp_cid) == comp_home_struct
        and locs.get(comp_cid) == comp_bed_room
        and schedule_model._journey_of(conn, comp_cid) is None,
        f"anchor={_anchor_of(comp_cid)} live={locs.get(comp_cid)}",
    )

    # ------------------------------------------------------------------
    # RH6: drop_from_last_trip leaves trip_id, from, to and mode unchanged,
    # returns 0 for ids not in it, and writes nothing when last_trip is empty.
    # ------------------------------------------------------------------
    print("\n--- RH6: drop_from_last_trip ---")
    seeded_lt = {
        "trip_id": "trip_rh6_check",
        "from": castle_id,
        "to": town_id,
        "mode": "horse",
        "companions": [comp_cid, extra_cid],
        "knights": ["ch_knight_rh6"],
        "guards": [guard_cid],
    }
    # Indented JSON so any unnecessary write would strip the indentation.
    seeded_raw = json.dumps(seeded_lt, indent=2)
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": seeded_raw})

    n_absent = journey_runtime.drop_from_last_trip(conn, ["ch_never_in_trip_999"])
    raw_after_absent = _raw_last_trip()

    n_removed = journey_runtime.drop_from_last_trip(
        conn, [comp_cid, "ch_knight_rh6"]
    )
    parsed_after = json.loads(_raw_last_trip() or "{}")

    # Empty last_trip checks: both '' and padded ' {} ' (an empty dict that
    # would change to '{}' if written).
    conn.execute("MATCH (g:GameState) SET g.last_trip = ''")
    n_empty_str = journey_runtime.drop_from_last_trip(conn, [guard_cid])
    raw_empty_str = _raw_last_trip()

    conn.execute("MATCH (g:GameState) SET g.last_trip = ' { } '")
    n_empty_dict = journey_runtime.drop_from_last_trip(conn, [guard_cid])
    raw_empty_dict = _raw_last_trip()

    check(
        "RH6",
        n_absent == 0
        and raw_after_absent == seeded_raw
        and n_removed == 2
        and parsed_after.get("trip_id") == "trip_rh6_check"
        and parsed_after.get("from") == castle_id
        and parsed_after.get("to") == town_id
        and parsed_after.get("mode") == "horse"
        and parsed_after.get("companions") == [extra_cid]
        and parsed_after.get("knights") == []
        and parsed_after.get("guards") == [guard_cid]
        and n_empty_str == 0
        and raw_empty_str == ""
        and n_empty_dict == 0
        and raw_empty_dict == " { } ",
        f"n_absent={n_absent}, absent_untouched={raw_after_absent == seeded_raw}, "
        f"n_removed={n_removed}, parsed={parsed_after}, "
        f"empty_str=({n_empty_str},{raw_empty_str!r}), "
        f"empty_dict=({n_empty_dict},{raw_empty_dict!r})",
    )

    # ------------------------------------------------------------------
    # RH8 (orchestrator, 2026-11-10): THE TRIGGER. The lord arrives in the town
    # with a companion and a guard, then sets out again with the guard only:
    # travel_api._send_left_behind_home sends the companion home (and nobody
    # else), she remembers it, and asking twice or from a castle does nothing.
    # ------------------------------------------------------------------
    print("\n--- RH8: the lord sets out from the town without her ---")
    import travel_api  # noqa: E402
    journey_runtime.arrive_party(conn, j_to_town, locs.__setitem__, [])
    tick_engine._player_arrival(j_to_town, [])
    _to8, cids8 = journey_runtime.last_trip_company(conn)
    row_out = {"from": town_id, "to": castle_id,
               "party": {"leader": pid, "companions": [], "knights": [], "guards": [guard_cid]}}
    from_castle = travel_api._send_left_behind_home(
        {"from": castle_id, "party": {"companions": [], "knights": [], "guards": []}}, pid)
    from db import idle_engine as _ie8
    tailed8 = comp_cid in _ie8.active_followers()
    sent8 = travel_api._send_left_behind_home(row_out, pid)
    check(
        "RH8 her tail on the lord ends when she is sent home",
        comp_cid not in _ie8.active_followers(),
        f"had a tail before={tailed8}",
    )
    _to8b, cids8b = journey_runtime.last_trip_company(conn)
    home8 = (_anchor_of(comp_cid) == comp_home_struct
             or schedule_model._journey_of(conn, comp_cid) is not None)
    mem8 = _rows(
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.id STARTS WITH $p RETURN m.subjective_summary ORDER BY m.id",
        {"id": comp_cid, "p": f"mem_left_{comp_cid}_"})
    again8 = travel_api._send_left_behind_home(row_out, pid)
    check(
        "RH8 setting out from the town without her sends her home, and only her",
        comp_cid in cids8 and guard_cid in cids8
        and from_castle == [] and sent8 == [comp_cid] and home8
        and comp_cid not in cids8b and guard_cid in cids8b
        and again8 == [],
        f"before={sorted(cids8)} from_castle={from_castle} sent={sent8} "
        f"home={home8} after={sorted(cids8b)} again={again8}",
    )
    check(
        "RH8 she has one memory of being left, naming the town, and the lord has none",
        len(mem8) == 1 and "without me" in str(mem8[0][0])
        and not _rows(
            "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE m.id STARTS WITH 'mem_left_' RETURN m.id", {"id": pid}),
        f"mem={mem8}",
    )

    # ------------------------------------------------------------------
    # RH9 (orchestrator, 2026-11-10): THE LORD DIES IN THE TOWN. The guard is
    # still of his company there (RH8 left him). clear_dead_player_travel
    # wiped last_trip and left the company standing in the town for ever; it
    # now sends each home first, except whoever bring_home keeps (the heir).
    # ------------------------------------------------------------------
    print("\n--- RH9: the lord dies in the town: his company goes home ---")
    g_anchor9 = _anchor_of(guard_cid)
    can9 = ride_home.can_send_home(conn, guard_cid)
    travel_api.clear_dead_player_travel(conn, keep=(guard_cid,))
    kept9 = (_anchor_of(guard_cid) == g_anchor9
             and schedule_model._journey_of(conn, guard_cid) is None)
    raw9a = _raw_last_trip()
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
        "trip_id": "rh9", "from": castle_id, "to": town_id, "mode": "horse",
        "companions": [], "knights": [], "guards": [guard_cid]})})
    travel_api.clear_dead_player_travel(conn)
    gone9 = (_anchor_of(guard_cid) != g_anchor9
             or schedule_model._journey_of(conn, guard_cid) is not None)
    check(
        "RH9 a dead lord's company in a town is sent home before last_trip is wiped; the kept one (the heir) is not",
        can9[0] and kept9 and not raw9a and gone9 and not _raw_last_trip(),
        f"can_send_home={can9} kept={kept9} raw_after_keep={raw9a!r} gone={gone9} "
        f"raw_after={_raw_last_trip()!r}",
    )

finally:
    try:
        conn.close()
    except Exception:
        pass
    try:
        main.db.close()
    except Exception:
        pass
    pass  # the runner owns and deletes the world copy

print(f"\n=== ride_home_probe: {PASS} passed, {FAIL} failed ===")
if FAIL:
    sys.exit(1)
