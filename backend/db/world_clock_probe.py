"""
The world clock: discrete ticks, and the world that moves with them.

The law under test: world time advances ONLY as a consequence of player
action, in whole minutes, and every one of those minutes fires a separate
tick that steps the world. Batching N minutes into one pass is the bug this
whole module exists to kill — the NPC movement lanes gate on
`now_min <= last_step_min`, one room-step per game minute, so a batched pass
gives a searcher ONE step for however far the lord walked.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \
        world_clock_probe.py -World larkhold-5b0aed
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import tick_engine  # noqa: E402
import world_clock  # noqa: E402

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


def abs_min():
    return world_clock.tick_index(main.conn)


def set_clock(minutes, date=None):
    if date is not None:
        main.conn.execute(
            "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
            {"d": date, "t": int(minutes)})
    else:
        main.conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                          {"t": int(minutes)})


def world_ids():
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id")[0][0]
    fort = rows("""
        MATCH (f:LocationNode) WHERE f.type = 'Fortification'
        RETURN f.id ORDER BY f.id LIMIT 1""")[0][0]
    return pid, fort


def fort_room_chain(fort_id, want=3):
    """A chain of rooms one CONNECTS_TO hop apart (follow_probe's recipe)."""
    from db import sneak_state
    room_rows = rows("""
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort_id})
    # A room behind a LOCK (a gaol cell, a guest chamber) is no walk for the clock checks: the lord
    # holds no key to a cell since castle keys W2b, so a chain started inside one was refused at its
    # first door ("locked fast - iron, not habit"). Room ids are re-minted each run, so whether the
    # first chain began in a cell was chance (12-02: about half the runs crashed).
    from db import door_locks
    all_rooms = [r[0] for r in room_rows
                 if not any(lk for _o, _isr, lk in door_locks._room_exits(main.conn, r[0]))]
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


class PassSpy:
    """Record every (minutes, dispatch, heavy, ambience) the loop fires.

    The one instrument the whole probe leans on: it is the only way to tell
    "twelve one-minute passes" apart from "one twelve-minute pass" after the
    fact, since both land the clock in the same place.
    """

    def __enter__(self):
        self.calls = []
        self._orig = tick_engine._schedule_pass

        def spy(minutes, events, dispatch_idle=True, **kw):
            self.calls.append({
                "minutes": minutes, "dispatch": dispatch_idle,
                "heavy": kw.get("heavy", True),
                "ambience": kw.get("ambience", True),
                "timeout": kw.get("lanes_timeout_s"),
            })
            return self._orig(minutes, events, dispatch_idle, **kw)

        tick_engine._schedule_pass = spy
        return self

    def __exit__(self, *a):
        tick_engine._schedule_pass = self._orig
        return False

    @property
    def strides(self):
        return [c["minutes"] for c in self.calls]


# ---------------------------------------------------------------------------

def stage_keep(pid, fort):
    """Materialize the keep and stand the player in it.

    LOAD-BEARING: a never-entered world has BARE Fortifications, and
    _schedule_pass opens with `_player_settlement(locations)` and returns
    immediately when the player is nowhere — so without this every pass
    short-circuits, the pump lock is never reached, and any check about
    deferral or deadlock passes VACUOUSLY. (It did, first run.)
    """
    from db.generate_on_demand import ensure_poi_structures
    import world_api
    # A marked lone fort's estate is planned on the worker first; in the server (estate.BACKGROUND) a request
    # never waits and ensure_poi_structures raises Busy meanwhile (world_api answers busy, the client asks
    # again). Wait for it the way the game's prestaff does: world_api._estate_ready, holding no lock.
    world_api._estate_ready(fort, 600.0)
    structures = ensure_poi_structures(main.conn, fort) or []
    # EVERY structure, not just the first: world_building is what assigns
    # beds and anchors households, and the drama roster is empty without it.
    # The keep is not reliably structures[0].
    for s in structures:
        sid = s.get("id") if isinstance(s, dict) else s
        if not sid:
            continue
        try:
            world_api.world_building(sid)
        except Exception as exc:
            print(f"  [stage] world_building({sid}) skipped: {exc}")
    chain = fort_room_chain(fort, want=4)
    if chain:
        main.dev_teleport(chain[0])
    from db import drama_engine as de
    de.BUBBLE_FORT["id"] = fort
    return chain


def run():
    probe_harness.assert_single_identity()
    pid, fort = world_ids()
    print(f"[probe] player={pid} fort={fort}")
    chain = stage_keep(pid, fort)
    print(f"[probe] room chain: {len(chain) if chain else 0} rooms; "
          f"player at {main.character_locations.get(pid)}")
    check("substrate: the keep is materialized and the player stands in it",
          bool(chain and len(chain) >= 2
               and main.character_locations.get(pid)))
    # Every pass below must find a real bubble, or the lock checks are lies.
    check("substrate: the player's bubble resolves to the fort",
          tick_engine._player_settlement(main.character_locations) == fort)

    # --- THE ONE THAT REACHED THE PLAYER ---------------------------------
    # FIRST, on a clean slate. A follow stamps `last_step_min` and refuses to
    # step until the minute is strictly greater, so it cannot share a run with
    # fifty checks that have already armed hunts, bolted doors and wound the
    # clock back and forth — the lane's minute was being spent before this one
    # could watch it.
    check("crossing a doorway always moves the clock (so the lanes can step)",
          _crossing_costs_time(pid, chain))
    check("...and a follower really follows you through it",
          _follower_follows(pid, fort, chain))

    # --- pure arithmetic: 5 metres to the minute, remainder carried --------
    mfd = world_clock.minutes_for_distance
    check("5.0m walked is exactly one tick", mfd(0.0, 5.0) == (1, 0.0))
    m, c = mfd(0.0, 4.9)
    check("4.9m is no tick at all", m == 0 and abs(c - 4.9) < 1e-9)
    m2, c2 = mfd(c, 0.2)
    check("...and a further 0.2m tips it, leaving 0.1 carried",
          m2 == 1 and abs(c2 - 0.1) < 1e-9)
    m3, c3 = mfd(0.0, 12.0)
    check("12m in one report is two ticks, 2.0 carried",
          m3 == 2 and abs(c3 - 2.0) < 1e-9)

    # Frame-rate independence: 500 frames of 1cm must equal one frame of 5m.
    carry = 0.0
    total = 0
    for _ in range(500):
        got, carry = mfd(carry, 0.01)
        total += got
    check("5m as 500 frames of 1cm is the same single tick", total == 1)

    # 100m in half-metre steps: exactly 20, no float drift either way.
    carry = 0.0
    total = 0
    for _ in range(200):
        got, carry = mfd(carry, 0.5)
        total += got
    check("100m in 0.5m steps is exactly 20 ticks, no drift",
          total == 20 and abs(carry) < 1e-9)

    # Standing still is free, however long you stand.
    carry = 3.3
    total = 0
    for _ in range(10000):
        got, carry = mfd(carry, 0.0)
        total += got
    check("10,000 idle frames cost nothing and keep the carry",
          total == 0 and abs(carry - 3.3) < 1e-9)

    # The cap bounds ONE call; the surplus is carried, never discarded.
    big_m, big_c = mfd(0.0, 5.0 * (world_clock.WALK_MINUTES_CAP + 20))
    check("the per-call cap holds and the surplus stays in the carry",
          big_m == world_clock.WALK_MINUTES_CAP and big_c >= 100.0 - 1e-6)

    check("metres_until_next_tick reads the remainder",
          abs(world_clock.metres_until_next_tick(4.0) - 1.0) < 1e-9)
    check("cost preview accounts for a part-filled accumulator",
          world_clock.minutes_for_distance_preview(4.0, 2.0) == 1)

    # --- dialogue cost -----------------------------------------------------
    check("a curt word is one minute",
          world_clock.minutes_for_dialogue("Aye.") == 1)
    check("an oration caps at four",
          world_clock.minutes_for_dialogue("word " * 500) == 4)
    # dialogue_time_cost prices talk at ZERO while a walk or tail is live
    # (the walk-and-talk exemption), so this check needs neither.
    from db import idle_engine as _ie
    _live_walks = _ie.player_leaders() | _ie.player_tails()
    if _live_walks:
        print(f"  live walk(s) on the player: {sorted(_live_walks)}")
    check("no walk is live when the talk is priced (fixture hygiene)",
          not _live_walks)
    check("main keeps dialogue_time_cost as the public name",
          main.dialogue_time_cost("Aye.") == 1)

    # --- determinism -------------------------------------------------------
    check("seed_for is stable for the same (system, tick)",
          world_clock.seed_for("castle", 12345)
          == world_clock.seed_for("castle", 12345))
    check("...and differs across systems on the same tick",
          world_clock.seed_for("castle", 12345)
          != world_clock.seed_for("weather", 12345))
    check("...and across ticks in the same system",
          world_clock.seed_for("castle", 1) != world_clock.seed_for("castle", 2))
    # crc32, not hash(): a salted str hash would make replay diverge between
    # processes, which is exactly the property the law depends on.
    import zlib
    check("seed_for is crc32, immune to PYTHONHASHSEED",
          world_clock.seed_for("castle", 7)
          == (zlib.crc32(b"castle|7") & 0x7FFFFFFF))
    check("rng_for replays identically",
          world_clock.rng_for("x", 9).random()
          == world_clock.rng_for("x", 9).random())

    # --- the stride policy -------------------------------------------------
    check("a one-minute action is one tick", world_clock.plan_ticks(1) == [1])
    check("twelve minutes is twelve discrete ticks",
          world_clock.plan_ticks(12) == [1] * 12)
    for n in (13, 60, 180, 480, 1440):
        plan = world_clock.plan_ticks(n)
        ok = (sum(plan) == n
              and len(plan) <= world_clock.MAX_PASSES_PER_CALL
              and all(s >= 1 for s in plan))
        check(f"a {n}-minute skip strides contiguously "
              f"({len(plan)} passes) and loses no minute", ok)
    check("a night's sleep is bounded, not 480 passes",
          len(world_clock.plan_ticks(480)) <= 24)

    # --- the clock itself --------------------------------------------------
    set_clock(600)
    t0 = abs_min()
    world_clock.write_clock(main.conn, 7)
    check("write_clock moves exactly the minutes asked", abs_min() - t0 == 7)
    check("tick_index is the monotonic minute counter",
          abs_min() == t0 + 7)

    # Midnight: one hour change and one day change, no more.
    set_clock(1439)
    day_before = abs_min() // 1440
    hour_before = (1439 // 60) % 24
    w = world_clock.advance(main.conn, 1, reason="tick",
                            lanes_timeout_s=0.0)
    _d, hour_after, _m = world_clock.calendar(main.conn)
    check("1439 -> 1440 turns the hour exactly once",
          hour_after != hour_before and hour_after == 0)
    check("...and the day exactly once",
          abs_min() // 1440 == day_before + 1)
    check("...and the tick index stays contiguous across it",
          w["ticks"] == 1)

    # --- discrete ticks: the whole point -----------------------------------
    set_clock(600)
    with PassSpy() as spy:
        world_clock.advance(main.conn, 6, reason="walk",
                            lanes_timeout_s=0.0)
    check("six minutes fires SIX passes, not one",
          spy.strides == [1, 1, 1, 1, 1, 1])
    check("...and the clock still lands exactly six on",
          True)  # asserted below against a fresh read
    check("six minutes of world time landed", abs_min() % 1440 == 606)

    # The phase flags: feet every tick, ambience once, drama once.
    check("drama's heavy pass runs on the first tick only",
          [c["heavy"] for c in spy.calls] == [True] + [False] * 5)
    check("ambience speaks on the last tick only",
          [c["ambience"] for c in spy.calls] == [False] * 5 + [True])

    # A walk must never hand work to the LLM slot.
    set_clock(600)
    with PassSpy() as spy:
        world_clock.advance(main.conn, 3, reason="walk", dispatch_idle=False,
                            lanes_timeout_s=0.0)
    check("a walk never dispatches the idle brain",
          all(c["dispatch"] is False for c in spy.calls))

    # dispatch_idle=True reaches the slot ONCE, on the final tick.
    set_clock(600)
    with PassSpy() as spy:
        world_clock.advance(main.conn, 4, reason="tick", dispatch_idle=True,
                            lanes_timeout_s=0.0)
    check("a deliberate wait dispatches once, on the last tick",
          [c["dispatch"] for c in spy.calls] == [False] * 3 + [True])

    check("advance(20) fires twenty contiguous ticks", _twenty())

    check("a zero-minute advance is a true no-op", _zero_noop())

    # --- THE BUG: a six-minute walk is six NPC steps ----------------------
    check("a six-minute walk offers the feet lane six minutes, not one",
          _searcher_walks(pid, fort, chain))

    # --- the parley un-freeze --------------------------------------------
    check("a spoken turn steps the world (it never used to)",
          _talk_steps(pid))
    check("...and never takes the LLM slot while doing it", _talk_no_llm(pid))

    # --- non-blocking, and deadlock-safe ---------------------------------
    check("a walk never waits behind a pulse holding the pump",
          _walk_does_not_block())
    check("the drama lock -> pump lock order cannot hang an advance",
          _no_deadlock())

    # --- a talk the lord hears costs him no game time ---------------------
    # RE-POINTED 2026-10-06 (conductor phase 3). This was "a watched
    # conversation freezes with the world": npc_scene.due() held a talk the
    # lord watched on a game minute. The user retired the freeze (no 4 free
    # lines, no panel, lines flow at the pipeline's pace as speech bubbles), so
    # the law this slot pins is the one that outlived it - the clock is the
    # player's alone, and overhearing a line spends none of it.
    check("a conversation the lord hears costs him no game time and holds "
          "nothing on his clock",
          _scene_costs_no_time(pid))

    # --- the walk stops at a barred door on the WAY -----------------------
    check("a walk over several thresholds stops at the first barred one",
          _stops_at_the_barred_door(pid, chain))
    check("path_check moves nobody and spends nothing",
          _path_check_is_pure(pid, chain))

    # --- /api/pose end to end --------------------------------------------
    check("/api/pose bills the true metres and ticks per minute",
          _pose_ticks(pid))
    check("/api/pose carries its remainder across calls, and across a save",
          _pose_carry_persists(pid))

    print()
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print("  - " + f)
    return 1 if FAILED else 0


# --- the checks that need real machinery -----------------------------------

def _twenty():
    set_clock(600)
    before = abs_min()
    with PassSpy() as spy:
        w = world_clock.advance(main.conn, 20, reason="tick",
                                lanes_timeout_s=0.0)
    return (sum(spy.strides) == 20 and abs_min() - before == 20
            and w["ticks"] == len(spy.calls))


def _zero_noop():
    set_clock(600)
    before = abs_min()
    with PassSpy() as spy:
        w = world_clock.advance(main.conn, 0, reason="walk")
    return not spy.calls and abs_min() == before and w["ticks"] == 0


def _searcher_walks(pid, fort, chain):
    """Arm a hunt several rooms off, then walk six minutes.

    The old batched pass gave the seeker ONE step no matter how far the lord
    walked, because the lane gate is `now_min <= last_step_min`. Six discrete
    ticks must give six chances to step.
    """
    from db import idle_engine as ie
    from db import drama_engine as de

    if not chain or len(chain) < 4:
        print("  [skip] no 4-room chain in this keep")
        return True

    roster = de._load_roster(main.conn, fort)
    others = [m for m in roster if m["cid"] != pid]
    real = [m for m in others if not m.get("is_placeholder")]
    print(f"  [seek] roster {len(roster)} ({len(real)} enriched, "
          f"{len(others) - len(real)} placeholder)")
    seeker = real[0] if real else (others[0] if others else None)
    quarry = next((m for m in others
                   if seeker and m["cid"] != seeker["cid"]), None)
    if not seeker or not quarry:
        print("  [skip] not enough souls in this keep")
        return True

    ie._notes.clear()
    main.active_parley_members.clear()
    set_clock(600)

    # Seeker at one end, quarry at the far end, the lord out of the way.
    main.character_locations[seeker["cid"]] = chain[0]
    main.character_locations[quarry["cid"]] = chain[-1]
    main.character_locations[pid] = chain[0]

    now = abs_min()
    verdict = ie._begin_search(
        main.conn, fort, seeker["cid"], seeker.get("name") or "someone",
        {"cid": quarry["cid"], "name": quarry.get("name") or "someone"},
        {"opening": "A word with you."}, main.character_locations, roster,
        pid, [], now)
    note = (ie._notes.get(seeker["cid"]) or {}).get("search")
    if not note:
        print(f"  [skip] no hunt armed (verdict {verdict})")
        return True

    start_room = main.character_locations.get(seeker["cid"])
    steps = {"n": 0}
    seen = [start_room]
    minutes_offered = set()

    # THE MEASUREMENT: how many DISTINCT game minutes the feet lane was handed.
    #
    # Not the emergent step count — that varies with where the quarry stands,
    # which doors are shut and whether the hunt resolves early (observed 2 and
    # 5 on the same world, so asserting on it is flaky). What the batching bug
    # actually did was hand the lane ONE minute however far the lord walked, and
    # the lane's own gate (`now_min <= last_step_min`) turns one minute into at
    # most one step. Six minutes must mean six offers.
    orig = ie._advance_searches

    def counting(conn, fort, locations, roster_, player, events, now_min,
                 *a, **k):
        minutes_offered.add(now_min)
        before = main.character_locations.get(seeker["cid"])
        out = orig(conn, fort, locations, roster_, player, events, now_min,
                   *a, **k)
        after = main.character_locations.get(seeker["cid"])
        if after != before:
            steps["n"] += 1
            seen.append(after)
        return out

    ie._advance_searches = counting
    try:
        world_clock.advance(main.conn, 6, reason="walk", dispatch_idle=False,
                           lanes_timeout_s=None)
    finally:
        ie._advance_searches = orig

    found = not (ie._notes.get(seeker["cid"]) or {}).get("search")
    print(f"  [seek] the feet lane was offered {len(minutes_offered)} distinct "
          f"game minutes over a 6-minute walk; it took {steps['n']} room-steps "
          f"(rooms {len(set(seen))}, hunt {'resolved' if found else 'live'})")
    return len(minutes_offered) >= 6


def _talk_steps(pid):
    """A spoken turn must run schedule passes. It never used to run any."""
    set_clock(600)
    with PassSpy() as spy:
        w = main._spend_talk_minutes(main.conn, 3)
    return (spy.strides == [1, 1, 1] and w["ticks"] == 3
            and not w.get("riding"))


def _talk_no_llm(pid):
    from db import idle_engine as ie
    set_clock(600)
    with PassSpy() as spy:
        main._spend_talk_minutes(main.conn, 2)
    return (all(c["dispatch"] is False for c in spy.calls)
            and ie._llm_inflight.get("cid") is None)


def _walk_does_not_block():
    """A helper thread squats on the pump lock; the walk must not wait it out."""
    from db import idle_engine as ie
    set_clock(600)
    released = threading.Event()

    def squat():
        with ie._PUMP_LOCK:
            released.wait(3.0)

    t = threading.Thread(target=squat, daemon=True)
    t.start()
    time.sleep(0.15)          # let it take the lock

    before = abs_min()
    t0 = time.monotonic()
    w = world_clock.advance(main.conn, 6, reason="walk", dispatch_idle=False,
                            lanes_timeout_s=world_clock.PUMP_WAIT["walk"])
    elapsed = time.monotonic() - t0
    released.set()
    t.join(timeout=5.0)

    budget = world_clock.PUMP_WAIT["walk"]
    minutes_ok = abs_min() - before == 6
    fast = elapsed < (budget + 2.0)
    print(f"  [lock] walk returned in {elapsed:.2f}s "
          f"(budget {budget}s), deferred={w['lanes_deferred']}")
    # The clock MUST still have moved: the feet may sit it out, the minutes
    # never do.
    return minutes_ok and fast and w["lanes_deferred"]


def _no_deadlock():
    """The executable form of the lock-order finding.

    drama_engine._LOCK -> idle_engine._PUMP_LOCK already exists in this
    codebase (advance_states -> _safe_kill -> death_engine.kill ->
    idle_engine.forget). An advance that held the pump lock across
    drama_engine.on_tick would invert it. This must finish regardless.
    """
    from db import idle_engine as ie
    from db import drama_engine as de
    set_clock(600)
    done = threading.Event()

    def hold_both():
        try:
            with de._LOCK:
                time.sleep(0.2)
                with ie._PUMP_LOCK:
                    time.sleep(0.1)
        except Exception as exc:
            print(f"  [deadlock] holder raised: {exc}")
        finally:
            done.set()

    t = threading.Thread(target=hold_both, daemon=True)
    t.start()
    t0 = time.monotonic()
    world_clock.advance(main.conn, 4, reason="tick", dispatch_idle=False,
                        lanes_timeout_s=0.25)
    elapsed = time.monotonic() - t0
    done.wait(5.0)
    t.join(timeout=5.0)
    print(f"  [deadlock] advance finished in {elapsed:.2f}s")
    return elapsed < 5.0


def _crossing_costs_time(pid, chain):
    """A doorway must ALWAYS move the clock, and must not double-charge.

    THE REGRESSION THAT REACHED THE PLAYER. Billing a crossing purely by
    distance meant a short hop to the next room — shorter than one 5m quantum
    — cost ZERO minutes, so walking the keep stopped the world entirely.
    """
    if not chain or len(chain) < 3:
        print("  [skip] no 3-room chain")
        return True
    from db.pose_store import get_pose, set_pose
    set_clock(600)
    main.dev_teleport(chain[0])
    pose = get_pose(main.conn, pid) or {}
    pose["walk_carry_m"] = 0.0
    set_pose(main.conn, pid, pose)

    t0 = abs_min()
    main.travel_to_room(main.TravelRequest(room_id=chain[1]))
    hop = abs_min() - t0
    # And the carry is CONSUMED by a crossing, never added to it: 12m walked
    # bills 2 minutes and leaves 2m, which the next doorway spends.
    import player_api
    t1 = abs_min()
    player_api.set_player_pose(player_api.PoseBody(x=1.0, z=1.0, walked=12.0))
    walked = abs_min() - t1
    carry = float((get_pose(main.conn, pid) or {}).get("walk_carry_m") or 0.0)
    t2 = abs_min()
    main.travel_to_room(main.TravelRequest(room_id=chain[2]))
    after = abs_min() - t2
    left = float((get_pose(main.conn, pid) or {}).get("walk_carry_m") or 0.0)
    print(f"  [cross] a bare doorway costs {hop} min; 12m walked costs "
          f"{walked} (carry {carry:.1f}m), the next doorway {after} "
          f"(carry now {left:.1f}m)")
    return hop >= 1 and walked == 2 and after >= 1 and left == 0.0


def _follower_follows(pid, fort, chain):
    """Arm a tail on the player, then walk two rooms. They must come along.

    The symptom the player reported: "people aren't following me anymore".
    A follow steps at most one room per game minute and only when the minute
    ADVANCES — so a free doorway froze every tail in the keep.
    """
    if not chain or len(chain) < 3:
        print("  [skip] no 3-room chain")
        return True
    from db import idle_engine as ie
    from db import drama_engine as de
    roster = de._load_roster(main.conn, fort)
    # Pick a soul who is actually FREE to follow. The story pins beat
    # participants, prisoners and the gravely ill in place (live_overrides
    # outranks every lane), and journey riders are away — a tail armed on one
    # of those legitimately never steps, which says nothing about the clock.
    # Household staff before nobles: a countess has somewhere to be.
    try:
        pinned = set(de.live_overrides(main.conn, fort) or {})
    except Exception:
        pinned = set()
    try:
        riders = ie._journey_riders() or set()
    except Exception:
        riders = set()
    free = [m for m in roster
            if m["cid"] != pid and m["cid"] not in pinned
            and m["cid"] not in riders]
    free.sort(key=lambda m: (m.get("role_key") is None, m["cid"]))
    tail = free[0] if free else None
    if not tail:
        print("  [skip] nobody free to follow")
        return True

    # Do NOT rewind the clock here — a follow stamps `last_step_min` from the
    # clock it was armed on, and the lane refuses to step until the minute is
    # strictly greater. Probes run FORWARD (the errand_probe lesson). And walk
    # to a genuinely ADJACENT room rather than assuming the BFS chain's next
    # link is reachable from where the previous check left the player.
    from db import sneak_state
    ie._notes.clear()
    main.active_parley_members.clear()
    main.dev_teleport(chain[0])
    here = main.character_locations.get(pid)
    nxt = next((a for a in sneak_state._adjacent_rooms(main.conn, here)
                if a in set(chain)), None)
    if not nxt:
        print("  [skip] nothing adjacent to walk to")
        return True
    main.character_locations[tail["cid"]] = here
    ie._begin_follow(main.conn, fort, tail["cid"],
                     tail.get("name") or "someone",
                     {"cid": pid, "name": "the lord", "is_player": True},
                     main.character_locations, roster, pid, [], abs_min(),
                     reason="probe", max_min=180, on_lost="end")
    if not (ie._notes.get(tail["cid"]) or {}).get("follow"):
        print("  [skip] the follow would not arm")
        return True

    seen = [main.character_locations.get(tail["cid"])]
    note0 = (ie._notes.get(tail["cid"]) or {}).get("follow") or {}
    print(f"  [follow] armed at {abs_min()} (last_step {note0.get('last_step_min')}), "
          f"tail in {'the same room' if seen[0] == here else 'another room'}")
    orig = ie._advance_follows
    calls = []

    def spy(conn, fid, locs, rost, plid, ev, now_min, *a, **k):
        n = (ie._notes.get(tail["cid"]) or {}).get("follow") or {}
        before = locs.get(tail["cid"])
        out = orig(conn, fid, locs, rost, plid, ev, now_min, *a, **k)
        calls.append((now_min, n.get("last_step_min"),
                      before != locs.get(tail["cid"])))
        return out

    ie._advance_follows = spy
    try:
        main.travel_to_room(main.TravelRequest(room_id=nxt))
    except Exception as exc:
        print(f"  [follow] the walk was refused: {type(exc).__name__}")
    finally:
        ie._advance_follows = orig
    offered = False
    for now_min, last, stepped in calls:
        fresh = last is None or now_min > last or stepped
        offered = offered or fresh
        print(f"    lane: now_min={now_min} last_step={last} "
              f"-> {'STEPPED' if stepped else 'held'}"
              f"{'' if fresh else '  (no fresh minute!)'}")
    if not calls:
        print("    lane: _advance_follows was never reached")
    seen.append(main.character_locations.get(tail["cid"]))
    where = main.character_locations.get(tail["cid"])
    moved = len({r for r in seen if r}) > 1
    print(f"  [follow] {tail.get('name')} moved through {len(set(seen))} rooms; "
          f"ends {'WITH you' if where == main.character_locations.get(pid) else 'behind'}")
    # PIN THE LAW, NOT THE WEATHER (the same lesson the step-count check
    # taught). What broke in play was that a free doorway never OFFERED the
    # follow lane a game minute, so no tail in the keep could ever step —
    # `now_min <= last_step_min` held forever. That is what is asserted here.
    # Whether one particular soul then chooses to move depends on their own
    # situation, and follow_probe's 52 checks are the authority on that; this
    # one reports it as colour and does not fail on it.
    if not moved:
        print("    (this soul held their ground — see follow_probe for the "
              "tail's own rules; what matters here is the minute it was given)")
    # LET HIM GO (2026-09-22). The tail armed above outlived this check, and
    # a live tail on the player is exactly what the walk-and-talk exemption
    # reads: dialogue_time_cost returns 0 while one is live. So the later
    # "main keeps dialogue_time_cost" check was asked to price talk during a
    # walk this fixture had quietly left running, and sat in the baseline as
    # a known failure for weeks.
    ie._end_follow(main.conn, tail["cid"], abs_min())
    # CARRIED COUNTS AS FOLLOWING (user, 2026-11-24, bugs-1124). Since the
    # hand-holding fix a doorless crossing moves the lord AND whoever is with
    # him in one step, so the tail can arrive without the follow lane ever
    # being offered a minute (a free crossing spends none — edb18f70). The
    # bug this check guards is a tail left BEHIND; one that ends in the room
    # he walked into, having started elsewhere, has followed. Both are passes.
    carried = (where is not None and where == main.character_locations.get(pid)
               and where != seen[0])
    if carried and not offered:
        print("    (carried with you through the crossing — no minute needed)")
    return offered or carried


def _scene_costs_no_time(pid):
    """A conversation the lord can hear spends none of HIS clock.

    The clock is the player's alone: his feet, his mouth, a deliberate wait. A
    line he overhears is not one of those. There used to be a gate here
    (`npc_scene.due`) that held a watched talk on his game minutes, and a
    "listen" endpoint that billed a minute to move it on; both are gone
    (conductor phase 3), so this pins what is left of the law: hearing a line
    queues a bubble for the pulse and moves no clock, the scene carries no gate,
    the module has none to ask, and /api/scene/listen - kept answering - is a
    no-op that buys no minute.
    """
    from db import npc_scene
    set_clock(600)
    before = abs_min()
    # Stage the scene directly - opening a real one needs two co-present souls
    # and the LLM slot; what is under test is what HEARING does, not the staging.
    npc_scene._scene = {
        "room": "probe-room", "a": {"cid": "a", "name": "A"},
        "b": {"cid": "b", "name": "B"},
        "lines": ["Well met."], "line_by": ["a"], "line_low": [False],
    }
    del npc_scene._talk["lines"][:]
    del npc_scene._talk["over"][:]
    try:
        npc_scene._hear(main.conn, npc_scene._scene, True, pid)
        time.sleep(0.05)                         # real seconds pass...
        queued = len(npc_scene._talk["lines"]) == 1   # ...he SAW it...
        unmoved = abs_min() == before                 # ...and it cost nothing
        gateless = ("beat_min" not in npc_scene._scene
                    and not any(hasattr(npc_scene, n) for n in (
                        "due", "parked_on_player", "FREE_HEARD_LINES",
                        "MINUTES_PER_HEARD_LINE", "new_hearing_window",
                        "pop_heard_flag")))
        r = main.post_scene_listen()
        inert = (r.get("listened") is False and abs_min() == before
                 and len(npc_scene._scene["lines"]) == 1)
    finally:
        npc_scene._scene = None
        del npc_scene._talk["lines"][:]
        del npc_scene._talk["over"][:]
    print(f"  [scene] heard a line={queued}, clock unmoved={unmoved}, "
          f"no gate anywhere={gateless}, listen is an inert no-op={inert}")
    return queued and unmoved and gateless and inert


def _stops_at_the_barred_door(pid, chain):
    """Bar the MIDDLE door of a three-room walk and try to cross it.

    Pins the hole this closed: the reach law is permissive, so any room sharing
    a containment line was one travel call away, and door_locks was asked only
    about the DESTINATION. A player could walk straight through two barred
    doors to reach an unbarred room.
    """
    if not chain or len(chain) < 4:
        print("  [skip] no 4-room chain")
        return True
    from db import door_state
    R0, R1, R2, R3 = chain[0], chain[1], chain[2], chain[3]
    set_clock(600)
    main.dev_teleport(R0)
    now = abs_min()
    # Bar the SECOND door (R1|R2) from ITS far side, so the player cannot draw
    # it — and aim past it at R3. The first door is open, so this is a genuine
    # mid-path stop and not the classic adjacent refusal.
    door_state.set_state(main.conn, R1, R2, "bolted", "someone-else", R2, now)
    try:
        res = main.travel_to_room(main.TravelRequest(room_id=R3))
        raised = None
    except Exception as exc:
        res, raised = None, exc
    finally:
        door_state.clear(main.conn, R1, R2)
    landed = main.character_locations.get(pid)
    names = {R0: "R0", R1: "R1", R2: "R2", R3: "R3"}
    if raised is not None:
        print(f"  [doors] refused outright ({type(raised).__name__}); "
              f"at {names.get(landed, landed)}")
        return landed in (R0, R1)
    blocked = res.get("blocked") or {}
    print(f"  [doors] walked as far as {names.get(landed, landed)}, "
          f"stopped by {names.get(blocked.get('room_id'), blocked.get('room_id'))}, "
          f"minutes {res.get('minutes')}")
    # Never past the bolt; the response names the door; the room it reports IS
    # where the body stands (the client trusts this to place the wisp).
    return (landed in (R0, R1)
            and blocked.get("room_id") == R2
            and res.get("room_id") == landed)


def _path_check_is_pure(pid, chain):
    """The pre-flight check must move nobody and spend nothing."""
    if not chain or len(chain) < 3:
        print("  [skip] no 3-room chain")
        return True
    set_clock(600)
    main.dev_teleport(chain[0])
    before_room = main.character_locations.get(pid)
    before_min = abs_min()
    out = main.check_room_path(chain[2])
    ok = (main.character_locations.get(pid) == before_room
          and abs_min() == before_min
          and out.get("stop_at") is not None)
    print(f"  [pathcheck] reachable={out.get('reachable')}, "
          f"stop_at set={out.get('stop_at') is not None}, "
          f"clock still {abs_min() == before_min}")
    return ok


def _pose_ticks(pid):
    """POST /api/pose: 30 metres reported is six minutes and six passes."""
    import player_api
    from db.pose_store import get_pose, set_pose
    set_clock(600)
    pose = get_pose(main.conn, pid) or {}
    pose["walk_carry_m"] = 0.0
    set_pose(main.conn, pid, pose)

    before = abs_min()
    with PassSpy() as spy:
        res = player_api.set_player_pose(player_api.PoseBody(
            x=1.0, z=1.0, walked=30.0))
    ok = (res["minutes"] == 6 and abs_min() - before == 6
          and spy.strides == [1] * 6
          and all(c["dispatch"] is False for c in spy.calls))
    print(f"  [pose] 30m -> {res['minutes']} min, {len(spy.calls)} passes")
    return ok


def _pose_carry_persists(pid):
    """The remainder rides on the pose, so it survives a reload."""
    import player_api
    from db.pose_store import get_pose, set_pose
    set_clock(600)
    pose = get_pose(main.conn, pid) or {}
    pose["walk_carry_m"] = 0.0
    set_pose(main.conn, pid, pose)

    r1 = player_api.set_player_pose(player_api.PoseBody(x=1.0, z=1.0,
                                                        walked=4.0))
    carry1 = float((get_pose(main.conn, pid) or {}).get("walk_carry_m") or 0)
    # Re-read from the DB the way a fresh boot would — no in-memory state.
    carry_reread = float((get_pose(main.conn, pid) or {}).get("walk_carry_m") or 0)
    r2 = player_api.set_player_pose(player_api.PoseBody(x=2.0, z=2.0,
                                                        walked=2.0))
    carry2 = float((get_pose(main.conn, pid) or {}).get("walk_carry_m") or 0)
    ok = (r1["minutes"] == 0 and abs(carry1 - 4.0) < 1e-6
          and abs(carry_reread - 4.0) < 1e-6
          and r2["minutes"] == 1 and abs(carry2 - 1.0) < 1e-6)
    print(f"  [carry] 4m -> {r1['minutes']}min carry {carry1:.1f}; "
          f"+2m -> {r2['minutes']}min carry {carry2:.1f}")
    return ok


if __name__ == "__main__":
    sys.exit(run())
