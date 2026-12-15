"""
Movement/location CHARACTERIZATION probe (movement-overhaul W0).

Before the move_engine refactor touches a line, this pins how the player's
position ACTUALLY moves today — the dual store (character_locations dict +
LOCATED_IN edge), the clock, the door law, the parley carry-or-close, journey
arrival, and the deed passage. Every W3 behavior CHANGE flips a marked
assertion here on purpose; everything else must stay green through the whole
overhaul.

Checks marked [W3-FLIPS] document current behavior the refactor deliberately
changes (council_chamber literal, Structure ids held raw, no reach guard).

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 move_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db import probe_fixtures  # noqa: E402

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
from fastapi import HTTPException  # noqa: E402

from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def clock():
    return rows("MATCH (g:GameState) RETURN g.current_time")[0][0]


def set_clock(minutes):
    main.conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                      {"t": int(minutes)})


def edge_of(cid):
    r = rows("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
             "RETURN l.id", {"id": cid})
    return r[0][0] if r else None


def both_stores(cid):
    return main.character_locations.get(cid), edge_of(cid)


def travel(room_id):
    return main.travel_to_room(main.TravelRequest(room_id=room_id))


def fort_room_chain(fort_id, want=4):
    """A chain of rooms one CONNECTS_TO hop apart (follow_probe's recipe)."""
    from db import sneak_state
    room_rows = rows("""
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort_id})
    all_rooms = [r[0] for r in room_rows]
    for start in all_rooms:
        parent = {start: None}
        frontier = [start]
        while frontier:
            nxt = []
            for r in frontier:
                for adj in sneak_state._adjacent_rooms(main.conn, r):
                    if adj in parent or adj not in set(all_rooms):
                        continue
                    parent[adj] = r
                    nxt.append(adj)
            frontier = nxt
        # longest chain back from the farthest leaf
        far = max(parent, key=lambda r: _depth(parent, r))
        chain = [far]
        while parent[chain[-1]] is not None:
            chain.append(parent[chain[-1]])
        chain.reverse()
        if len(chain) >= want:
            return chain
    return None


def _depth(parent, node):
    d = 0
    while parent[node] is not None:
        node = parent[node]
        d += 1
    return d


def structure_of(room_id):
    r = rows("MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) "
             "WHERE b.type = 'Structure' RETURN b.id LIMIT 1", {"rid": room_id})
    return r[0][0] if r else None


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    probe_harness.assert_single_identity()

    from db import drama_engine as de
    from db import idle_engine as ie
    from db import pose_store
    from db import post_engine as pe
    import tick_engine

    player, _npcs = main.fetch_characters(main.conn)
    pid = player["id"]
    place = pe.place_of_char(main.conn, pid)

    # The probe's stage is the PLAYER'S OWN FORT — found by walking the
    # containment ancestry up from wherever they anchor. On a world whose
    # keep was never entered, the Fortification is BARE (interiors are lazy);
    # materialize it exactly the way first entry does.
    node = edge_of(pid) or main.character_locations.get(pid)
    fort = None
    for _hop in range(8):
        if node is None:
            break
        t = rows("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": node})
        if t and t[0][0] == "Fortification":
            fort = node
            break
        up = rows("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                  "RETURN p.id LIMIT 1", {"id": node})
        node = up[0][0] if up else None
    if fort is None:
        best = rows("""
            MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode)
            WHERE f.type = 'Fortification'
              AND coalesce(c.is_placeholder, false) = false
            RETURN f.id, count(c) AS n ORDER BY n DESC LIMIT 1""")
        fort = best[0][0] if best else None
    print(f"  (player place: {place}; probe fort: {fort})")
    check("substrate: player + fort found", bool(pid and fort))

    from db.generate_on_demand import ensure_poi_structures
    structures = ensure_poi_structures(main.conn, fort)
    check("substrate: the fort has (or grew) structures", bool(structures))
    keep_id = None
    if structures:
        first = structures[0]
        keep_id = first.get("id") if isinstance(first, dict) else first
    if keep_id:
        # The FULL first-entry flow: the building payload assigns household
        # beds/anchors, which fort_roster (and so the drama roster) needs.
        import world_api
        world_api.world_building(keep_id)

    chain = fort_room_chain(fort, want=4)
    check("substrate: a 4-room chain exists", bool(chain and len(chain) >= 4))
    if not chain or len(chain) < 4:
        raise SystemExit("no usable room chain — wrong world?")
    R0, R1, R2, R3 = chain[:4]

    other = rows("""
        MATCH (s:LocationNode) WHERE s.type = 'Settlement' AND s.id <> $f
        RETURN s.id LIMIT 1""", {"f": fort})
    s2 = other[0][0] if other else None
    s2_room_rows = rows("""
        MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id LIMIT 1""", {"s": s2}) if s2 else []
    s2_room = s2_room_rows[0][0] if s2_room_rows else None
    if s2 and not s2_room:
        # Town lots are lazy too — wake one, the way a door click does.
        from db.generate_on_demand import materialize_single_lot
        try:
            sid, _gen = materialize_single_lot(main.conn, s2, 0)
            got = rows("""
                MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)
                WHERE r.type = 'Room' RETURN r.id LIMIT 1""", {"b": sid})
            s2_room = got[0][0] if got else None
        except Exception as ex:
            print(f"  (lot materialization failed: {ex})")
    check("substrate: a second settlement with a room exists",
          bool(s2 and s2_room))

    set_clock(600)  # midday: no night bars, no midnight rollover mid-probe

    # --- S1: boot healing (was: the council_chamber literal) -----------------
    before = main.character_locations.get(pid)
    main.character_locations.pop(pid, None)
    main.conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": pid})
    main.ensure_character_locations(player, [])
    healed = main.character_locations.get(pid)
    healed_real = bool(healed) and healed != "council_chamber" and bool(rows(
        "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": healed}))
    check("boot with no edge HEALS to a real place (no literals)",
          healed_real)
    check("boot healing writes BOTH stores", edge_of(pid) == healed)
    main.dev_teleport(R0)  # restore sanity via the both-store dev writer
    d, e = both_stores(pid)
    check("dev/teleport writes BOTH stores", d == R0 and e == R0)
    _ = before  # (documented: pre-probe location discarded on the copy)

    # --- S2: plain adjacent travel -------------------------------------------
    t0 = clock()
    res = travel(R1)
    d, e = both_stores(pid)
    check("travel: response success + resolved room echoed",
          res.get("status") == "success" and res.get("room_id") == R1)
    check("travel: writes BOTH stores", d == R1 and e == R1)
    # [CLOCK-FLIPS] The world-clock epic moved walking's cost to DISTANCE — the
    # client's odometer bills the real path at 5m/minute WHILE the feet move —
    # so a threshold no longer adds a flat minute ON TOP of the metres. Instead
    # it FLUSHES the carried metres and consumes them, worth at least one
    # minute.
    #
    # The "at least one" is not a fudge; it is load-bearing, and playtest
    # taught it. Charged purely by distance, a hop to the next room is usually
    # shorter than one 5m quantum, so a doorway cost ZERO and the clock stood
    # still — and everything paced per game minute starved. Followers stopped
    # following (their lane gates on `now_min <= last_step_min`), hunts and
    # errands froze, and a parley partner who could not follow was dropped.
    # A crossing must always move the world.
    check("travel: a threshold always costs at least a minute — the lanes "
          "step on it [CLOCK-FLIPS]", clock() >= t0 + 1)
    check("travel: solo walk reports parley_kept=False",
          res.get("parley_kept") is False)

    # --- S3: travel to a Structure id ----------------------------------------
    struct = structure_of(R1)
    check("substrate: parent structure found", bool(struct))
    res = travel(struct)
    d, e = both_stores(pid)
    check("travel(Structure) resolves to its entrance Room — you cannot "
          "stand AT a building (both stores agree)",
          d == e == res.get("room_id") and d != struct
          and structure_of(d) == struct)

    # --- S3b: THE YANK, fixed (found by this probe, 2026-07-16) --------------
    # _castle_pass used to iterate fort_roster WITHOUT exclude_player, so a
    # Structure-anchored player joined the castle roster and was re-homed
    # to the lord's scheduled room on every clock advance ("it put me
    # somewhere completely different"). W3: the pass excludes the player;
    # even a hand-forced Structure anchor cannot be yanked.
    import random as _rnd
    main.character_locations[pid] = struct  # hand-forced worst case
    yanked_hour = None
    for probe_hour in (23, 10, 13, 20):
        tick_engine._castle_pass(
            fort, probe_hour, "1066-01-05", main.character_locations,
            set(), [], _rnd.Random(12345))
        if main.character_locations.get(pid) != struct:
            yanked_hour = probe_hour
            break
    check("the castle pass NEVER moves the player (the yank is fixed)",
          yanked_hour is None
          and main.character_locations.get(pid) == struct)
    main.dev_teleport(R0)  # back to a sane both-store footing

    # --- S4: step outside to the settlement/fort node ------------------------
    res = travel(fort)
    d, e = both_stores(pid)
    check("travel(outdoor node): writes BOTH stores", d == fort and e == fort)

    # --- S11: the reach guard ---------------------------------------------
    main.dev_teleport(R0)
    t0 = clock()
    code = None
    try:
        travel(s2_room)
    except HTTPException as ex:
        code = ex.status_code
    d, e = both_stores(pid)
    check("a cross-settlement room walk refuses with 409 too_far "
          "(that distance is a journey)",
          code == 409 and d == R0 and e == R0 and clock() == t0)

    # --- S12: entering a Structure from its grounds = a real enter -----------
    main.dev_teleport(fort)
    res = travel(keep_id)
    d, e = both_stores(pid)
    check("entering the keep from its grounds lands in the entrance hall",
          d == e == res.get("room_id") and structure_of(d) == keep_id)
    keep_room_set = set(rows_of_keep := [r[0] for r in rows(
        "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id", {"b": keep_id})])
    staged = sum(1 for c, v in main.character_locations.items()
                 if v in keep_room_set and c != pid)
    check(f"the arrival snapshot peopled the keep (staged={staged})",
          staged >= 5)

    # --- S13: idempotent no-op ------------------------------------------------
    main.dev_teleport(R0)
    t0 = clock()
    res = travel(R0)
    check("moving to where you stand is a free no-op (no clock, no yank)",
          res.get("noop") is True and res.get("minutes") == 0
          and clock() == t0 and both_stores(pid)[0] == R0)

    # --- S14: the ONE presence derivation + the pose scene-ref ---------------
    import player_api as papi
    main.dev_teleport(R0)
    county_row = rows("MATCH (p:LocationNode)-[:CONTAINS]->"
                      "(f:LocationNode {id: $f}) RETURN p.id LIMIT 1",
                      {"f": fort})
    county_id = county_row[0][0] if county_row else None
    truth = [
        ("own room", R0, True),
        ("own keep", keep_id, True),
        ("own fort", fort, True),
        ("own county", county_id, True),
        ("another settlement", s2, False),
        ("a room elsewhere", s2_room, False),
    ]
    ok = True
    for label, node_q, want in truth:
        if node_q is None:
            continue
        got = papi.player_presence(node_q)["present"]
        if got is not want:
            print(f"  (presence mismatch: {label} -> {got}, want {want})")
            ok = False
    check("presence truth-table: room/keep/fort/county true, "
          "elsewhere false", ok)

    papi.set_player_pose(papi.PoseBody(x=5.0, z=6.5, walked=0.0, ref=fort))
    stored = pose_store.get_pose(main.conn, pid)
    check("pose: a valid scene-ref (the fort, an ancestor) is stored "
          "verbatim", bool(stored) and stored.get("ref") == fort
          and stored.get("x") == 5.0)
    check("presence reports the pose as belonging to that scene",
          papi.player_presence(fort)["pose_valid"] is True)

    papi.set_player_pose(papi.PoseBody(x=1.0, z=2.0, walked=0.0, ref=s2))
    stored = pose_store.get_pose(main.conn, pid)
    check("pose: a bogus scene-ref falls back to the located node",
          bool(stored) and stored.get("ref") == R0)
    pose_store.clear_pose(main.conn, pid)

    # --- S5: a locked door stops the walk (423, nothing moves) ---------------
    main.dev_teleport(R0)
    main.conn.execute(
        "MATCH (a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode {id: $rid}) "
        "SET e.locked = true", {"rid": R1})
    main.conn.execute(
        "MATCH (b:LocationNode {id: $rid})-[e:CONNECTS_TO]->(a:LocationNode) "
        "SET e.locked = true", {"rid": R1})
    from db import door_locks
    # The door law (doors epic WP2): an iron lock turns for its key-holders,
    # and the lord of the seat holds every key in his own keep — so for THIS
    # check (a lock refusal stops the walk) he is made keyless. What is
    # pinned is unchanged: a door the walker cannot pass raises 423 and
    # moves nothing.
    door_locks._LOCK_MEMO.clear()
    door_locks._GEO.clear()
    _orig_holds_key = door_locks.holds_key
    door_locks.holds_key = lambda *a, **k: False
    allowed, narr, can_knock = door_locks.door_state(
        main.conn, player, R1, de.now_abs(main.conn),
        locations=main.character_locations)
    check("locked door: door_state refuses with a knock offer",
          allowed is False and bool(can_knock))
    t0 = clock()
    code = None
    detail = None
    try:
        travel(R1)
    except HTTPException as ex:
        code, detail = ex.status_code, ex.detail
    d, e = both_stores(pid)
    check("locked door: travel raises 423 with narration + can_knock",
          code == 423 and isinstance(detail, dict) and detail.get("can_knock"))
    check("locked door: neither store nor clock moved",
          d == R0 and e == R0 and clock() == t0)
    door_locks.holds_key = _orig_holds_key
    main.conn.execute(
        "MATCH (a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode {id: $rid}) "
        "SET e.locked = false", {"rid": R1})
    main.conn.execute(
        "MATCH (b:LocationNode {id: $rid})-[e:CONNECTS_TO]->(a:LocationNode) "
        "SET e.locked = false", {"rid": R1})
    door_locks._LOCK_MEMO.clear()   # the door geometry is memoised
    door_locks._GEO.clear()

    # --- S6: the lock check fails OPEN ----------------------------------------
    orig_door_state = door_locks.door_state

    def _boom(*a, **k):
        raise RuntimeError("probe: lock oracle down")

    door_locks.door_state = _boom
    try:
        res = travel(R1)
        ok = res.get("status") == "success"
    except Exception:
        ok = False
    finally:
        door_locks.door_state = orig_door_state
    d, e = both_stores(pid)
    check("lock check fails OPEN: a broken oracle never bars the door",
          ok and d == R1 and e == R1)

    # --- S7: parley walk-and-talk carries a tailing partner -------------------
    roster = de._load_roster(main.conn, fort)
    # A resident anchors AT the fort node (unmaterialized worlds) or at a
    # Structure beneath it (assigned households) — accept both shapes.
    resident_ids = {r[0] for r in rows("""
        MATCH (c:Character)-[:LOCATED_IN]->(x:LocationNode)
        WHERE (x.id = $fid
               OR EXISTS { MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(x) })
          AND coalesce(c.is_placeholder, false) = false
        RETURN c.id""", {"fid": fort})}
    cands = [m for m in roster
             if not m.get("is_placeholder") and m["cid"] in resident_ids
             and not m.get("is_player")]
    cands.sort(key=lambda m: m["cid"])
    print(f"  (roster={len(roster)} residents={len(resident_ids)} "
          f"cands={len(cands)})")
    check("substrate: two enriched fort residents", len(cands) >= 2)
    A, B = cands[0]["cid"], cands[1]["cid"]

    ie._notes.clear()
    main.character_locations[A] = R1  # at the player's side
    events = []
    now = de.now_abs(main.conn)
    applied = ie._begin_follow(
        main.conn, fort, A, cands[0]["name"],
        {"cid": pid, "name": player.get("name") or "the lord"},
        main.character_locations, roster, pid, events, now)
    check("substrate: partner tails the player", applied == "follow:begin"
          and A in ie.player_tails())

    main.active_parley_members.clear()
    main.active_parley_members.update({pid, A})
    res = travel(R2)
    check("parley carry: every-partner-tailing keeps the scene "
          "(parley_kept=True, mode stays parley)",
          res.get("parley_kept") is True
          and res.get("current_mode") == "parley")
    check("parley carry: the follower crosses at the player's side",
          main.character_locations.get(A) == R2)
    check("parley carry: the member set survives the move",
          A in main.active_parley_members)

    # A no-op mid-parley must not close the scene (the resync guarantee).
    t0 = clock()
    res = travel(R2)
    check("no-op mid-parley: the conversation survives, nothing moves",
          res.get("noop") is True and res.get("parley_kept") is True
          and A in main.active_parley_members and clock() == t0)

    # --- S8: walking off ends the scene (reckoning + summarize + clears) -----
    try:
        ie._end_follow(A)
    except TypeError:
        try:
            ie._end_follow(main.conn, A)
        except Exception:
            ie._notes.get(A, {}).pop("follow", None)
    except Exception:
        ie._notes.get(A, {}).pop("follow", None)
    check("substrate: the tail is off", A not in ie.player_tails())

    called = {}
    orig_fire = main.fire_reckoning
    orig_sum = main.check_and_summarize_leavers
    main.fire_reckoning = lambda tag="reckoning", **k: called.__setitem__("fire", tag)
    main.check_and_summarize_leavers = lambda npcs: called.__setitem__("sum", True)
    try:
        main.active_parley_members.clear()
        main.active_parley_members.update({pid, A})
        res = travel(R1)
    finally:
        main.fire_reckoning = orig_fire
        main.check_and_summarize_leavers = orig_sum
    check("walk-off: parley closes (kept=False, mode solo)",
          res.get("parley_kept") is False and res.get("current_mode") == "solo")
    check("walk-off: the referee is summoned for the walked-off close",
          called.get("fire") == "reckoning/walked-off")
    check("walk-off: leavers head to LTM summarization", called.get("sum") is True)
    check("walk-off: the member roll is cleared",
          len(main.active_parley_members) == 0)
    mode = rows("MATCH (g:GameState) RETURN g.current_mode")[0][0]
    check("walk-off: GameState mode flips to solo", mode == "solo")

    # --- S15: the truthful present (the sister-ledgers lie) -------------------
    import move_engine
    _sched_here = {"activity": "At the ledgers", "node": {"id": R0}}
    main.character_locations[A] = R0
    check("truth: standing AT the duty's place reads as on-post",
          move_engine.at_scheduled_post(A, _sched_here) is True)
    main.character_locations[A] = R2
    check("truth: standing ELSEWHERE reads as off-post (no more "
          "'at her ledgers' from the middle of the street)",
          move_engine.at_scheduled_post(A, _sched_here) is False)
    _sched_fort = {"activity": "About the grounds", "node": {"id": fort}}
    check("truth: inside the duty's PLACE (a room under the fort) still "
          "counts as on-post",
          move_engine.at_scheduled_post(A, _sched_fort) is True)

    # --- S16: memory hygiene — the pile is bounded, the precious survive -----
    from db import memory_hygiene
    for i in range(60):
        probe_fixtures.create_cypher(main.conn, f"CREATE (m:MemoryNode {{id: 'probe_mem_{i}', "
             f"subjective_summary: 'a passing thought {i}', "
             f"memory_type: 'observation', importance: 1, "
             f"current_time: {i}}})")
        rows("MATCH (c:Character {id: $cid}), (m:MemoryNode {id: $mid}) "
             "CREATE (c)-[:HAS_MEMORY]->(m)",
             {"cid": A, "mid": f"probe_mem_{i}"})
    probe_fixtures.create_cypher(main.conn, "CREATE (m:MemoryNode {id: 'probe_mem_vital', "
         "subjective_summary: 'the day everything changed', "
         "memory_type: 'observation', importance: 9, current_time: 1, deed_id: ''})")
    rows("MATCH (c:Character {id: $cid}), (m:MemoryNode {id: 'probe_mem_vital'}) "
         "CREATE (c)-[:HAS_MEMORY]->(m)", {"cid": A})
    deleted = memory_hygiene.daily_prune(main.conn)
    left = rows("MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode) "
                "RETURN count(m)", {"cid": A})[0][0]
    vital = rows("MATCH (m:MemoryNode {id: 'probe_mem_vital'}) RETURN m.id")
    # The cap binds the PRUNABLE tail, not the whole pile: daily_prune keeps the
    # newest KEEP prunable rows PLUS everything protected (importance >=
    # IMPORTANT, a protected type, or still inside the short-term window). The
    # old assertion allowed KEEP + 5, which silently assumed a nearly-fresh
    # ledger — and this probe runs against a COPY OF THE LIVE WORLD, where a
    # soul who has been played carries far more than five protected memories.
    # Count them and assert the invariant that actually holds.
    import datetime as _dt_h
    _today_h = rows("MATCH (g:GameState) RETURN g.current_date")
    _today_h = _today_h[0][0] if _today_h else None
    _floor_h = (_today_h - _dt_h.timedelta(days=memory_hygiene.STM_WINDOW_DAYS)
                if isinstance(_today_h, _dt_h.date) else _dt_h.date.min)
    _prot = rows(
        "MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.importance >= $imp OR m.memory_type IN $types "
        "   OR m.current_date > $floor "
        "RETURN count(m)",
        {"cid": A, "imp": memory_hygiene.IMPORTANT,
         "types": list(memory_hygiene.PROTECTED_TYPES),
         "floor": _floor_h})[0][0]
    check(f"hygiene: an over-cap pile is pruned (deleted={deleted}, "
          f"left={left}, protected={_prot})",
          deleted > 0 and (left - _prot) <= memory_hygiene.KEEP + 5)
    check("hygiene: the unforgettable (importance 9) survives the knife",
          bool(vital))
    p_before = rows("MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m) "
                    "RETURN count(m)", {"pid": pid})[0][0]
    memory_hygiene.daily_prune(main.conn)
    p_after = rows("MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m) "
                   "RETURN count(m)", {"pid": pid})[0][0]
    check("hygiene: the player's chronicle is untouchable",
          p_before == p_after)

    # --- S10: the prose door lane is retired (doors epic WP3) ----------------
    # A typed deed used to carry the lord through a refused door
    # (_execute_passage, lock="grant"); prose never changes the world, so the
    # lane is gone and doors are the menu, the trespass chip and the lock pick.
    # trespass_probe drives the deed itself; here only the primitive's absence.
    import deed_engine
    main.dev_teleport(R1)
    check("deed passage: the prose door lane is retired",
          not hasattr(deed_engine, "_execute_passage")
          and not hasattr(deed_engine, "_match_passage"))
    main.dev_teleport(R0)   # where S10 always left the lord for S9

    # --- S9: journey arrival --------------------------------------------------
    # W5 (2026-11-12, commit 13cd2bd6): arriving at a drawn Settlement/Village
    # writes the gate pose on the road the party came by (_town_gate_pose), so
    # the settlement view and world_api._lord_spot agree on one place instead of
    # falling back to the castle moat's landing. Non-town arrivals keep the old
    # law and clear the pose (checked in S9c below). Ensure s2's layout is
    # cached so this passes on any world regardless of prior visits.
    from db.generate_on_demand import ensure_layout_geometry, load_cached_layout
    if s2 and load_cached_layout(s2) is None:
        ensure_layout_geometry(main.conn, s2, fit=True)
    pose_store.set_pose(main.conn, pid,
                        {"kind": "settlement", "ref": fort, "x": 3.0, "z": 4.0})
    check("substrate: a pose is set before the ride",
          pose_store.get_pose(main.conn, pid) is not None)
    tick_engine.start_journey(pid, player.get("name") or "the lord",
                              fort, s2, 5, [(0.0, 0.0), (1.0, 1.0)],
                              is_player=True)
    done = tick_engine.finish_journey(pid)
    d, e = both_stores(pid)
    check("arrival: the journey completes", done is True)
    check("arrival: writes BOTH stores to the destination",
          d == s2 and e == s2)
    arr_pose = pose_store.get_pose(main.conn, pid)
    check("arrival: a drawn town writes the gate pose at the destination "
          "(replaces the prior pose)",
          isinstance(arr_pose, dict)
          and arr_pose.get("kind") == "settlement"
          and arr_pose.get("ref") == s2
          and isinstance(arr_pose.get("x"), (int, float))
          and isinstance(arr_pose.get("z"), (int, float))
          and arr_pose.get("station") is None)

    # --- S9b: the arrival law — a distant town building -> its settlement ----
    s2_struct = structure_of(s2_room)
    tick_engine.start_journey(pid, player.get("name") or "the lord",
                              s2, s2_struct, 5, [(0.0, 0.0), (1.0, 1.0)],
                              is_player=True)
    tick_engine.finish_journey(pid)
    d, e = both_stores(pid)
    check("arrival law: a distant town building leaves you at its "
          "settlement (the client walks the last yards to the door)",
          d == e == s2)

    # --- S9c: the arrival law — HOME -> the entrance hall ---------------------
    tick_engine.start_journey(pid, player.get("name") or "the lord",
                              s2, keep_id, 5, [(0.0, 0.0), (1.0, 1.0)],
                              is_player=True)
    tick_engine.finish_journey(pid)
    d, e = both_stores(pid)
    check("arrival law: coming HOME lands you in your entrance hall",
          d == e and structure_of(d) == keep_id)
    check("arrival: a non-town arrival (home keep) clears the pose",
          pose_store.get_pose(main.conn, pid) is None)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print("  - " + f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
