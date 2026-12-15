"""Offline probe for Arrivals Part E: road-ahead key-cast enrichment & tick_engine wiring.

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe arrival_prep_probe

Covers:
  P1   BUBBLE_FORT & foreign castle pump scope (_player_settlement + _schedule_pass)
  P2   Multi-day gate — last day only (3-leg v2 journey: leg 0/1 empty, leg 2 queues)
  P3   Cast offices & priority order (NPC herald seated, never player's; host -> herald
       -> steward -> spouse -> heir -> resident council <= MAX_AHEAD_CAST; excludes
       courtiers' kin, low scullions, and infants < 2)
  P4   Background drip via tick_engine.queue_background (5 ms ENRICH_OVERRIDE,
       non-blocking caller thread, priority order, is_placeholder -> false)
  P5   Parley deferral via parley_session.defer_while_parley + drain_deferred()
  P6   Diversion (plan_amend to fort_B leg 0/3) and cancellation/dissolve abort
  P7   Unfinished queue on arrival at fort_A continues draining non-blockingly
  P8   Homecoming & town (Settlement/Village) destination exclusion
  P9   tick_engine._player_arrival -> arrivals.on_player_arrival(conn, pid, fort_id, now_min)
       invoked immediately after _gate_welcome
  P10  SOVEREIGN_NO_LLM=1 honesty (ENRICH_OVERRIDE = None returns [] and spawns 0 threads)
  P11  Connection guard & zero raw threading.Timer (_kick zero-Kuzu, parameterized queries,
       tick_engine.kuzu_guard serialization, on_slot_free busy-slot resume)
  P12  Road death game-over & succession cancellation (_advance_journeys early returns
       cancel arrival_prep; _still_bound_for rejects dead player and predecessor trip_key)
"""
import datetime
import os
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import db  # noqa: E402
import move_engine  # noqa: E402
import parley_session  # noqa: E402
import tick_engine  # noqa: E402
from db import (  # noqa: E402
    ages,
    arrival_prep,
    council_engine,
    death_engine,
    drama_engine,
    generate_on_demand,
    herald,
    household_generator,
    household_roles,
    knights,
    lieges,
    placeholder_generator,
    word,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else "")
    )


def q_rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def q_one(conn, query, params=None):
    r = q_rows(conn, query, params)
    return r[0] if r else None


def make_v2_journey(pid, from_id, to_id, leg_index, num_legs=3, trip_id="trip_probe"):
    legs = []
    for idx in range(num_legs):
        stop = {"type": "arrive"} if idx == num_legs - 1 else {"type": "camp"}
        legs.append({
            "day": idx + 1,
            "m0": idx * 300,
            "m1": (idx + 1) * 300,
            "stop": stop,
        })
    return {
        "v": 2,
        "trip_id": trip_id,
        "char_id": pid,
        "char_name": "Probe Lord",
        "from": from_id,
        "to": to_id,
        "is_player": True,
        "state": "riding",
        "leg_index": leg_index,
        "itinerary": legs,
        "minutes_total": num_legs * 300,
        "minutes_done": leg_index * 300,
        "party": {"companions": [], "knights": [], "guards": []},
    }


def set_thin(conn, cids, flag=True):
    ids = sorted({c for c in cids if c})
    if not ids:
        return
    conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids SET c.is_placeholder = $f",
        {"ids": ids, "f": bool(flag)},
    )


def mint_at_fort(conn, cid, name, dob, gender, fort_id, roles, is_noble=False):
    if not q_one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid}):
        placeholder_generator.insert_placeholder_char(
            conn,
            cid,
            name,
            dob,
            gender,
            is_noble=is_noble,
            roles=list(roles),
        )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $f, c.is_placeholder = true, c.roles = $r",
        {"c": cid, "f": fort_id, "r": list(roles)},
    )
    conn.execute(
        "MATCH (c:Character {id: $c})-[rel:LOCATED_IN]->(:LocationNode) DELETE rel",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) CREATE (c)-[:LOCATED_IN]->(f)",
        {"c": cid, "f": fort_id},
    )
    main.character_locations[cid] = fort_id
    return cid


def stage_queued_without_thread(conn, pid, companion_cid, journey):
    """Queue `journey` into arrival_prep._STATE without starting a worker thread,
    so synchronous cancellation/diversion tests never race Kuzu handles."""
    tick_engine._save_journeys([journey])
    main.active_parley_members = {pid, companion_cid}
    try:
        queued = arrival_prep.enrich_ahead(conn, journey)
    finally:
        main.active_parley_members.clear()
        with parley_session._deferred_lock:
            parley_session._deferred[:] = [
                rec for rec in parley_session._deferred
                if not str(rec[0] or "").startswith("arrival_prep:")
            ]
            for k in [k for k in parley_session._deferred_keys if str(k).startswith("arrival_prep:")]:
                parley_session._deferred_keys.discard(k)
    return queued


def run():
    conn = main.conn
    pid = lieges.player_id(conn)
    check("substrate: living player found", bool(pid), f"pid={pid!r}")

    home_fort = (
        move_engine._home_fort(pid)
        or knights.seat_fort_of(conn, knights.top_title_of(conn, pid), holder_cid=pid)
    )
    check("substrate: player home fort resolved", bool(home_fort), f"home_fort={home_fort!r}")

    # Pick two distinct NPC Fortifications (preferring seats where host_cid lives)
    tier_rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
    npc_forts = []
    for (fid,) in q_rows(
        conn,
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id",
    ):
        if fid == home_fort or knights.is_player_fort(conn, fid):
            continue
        hcid = household_roles.lord_of_keep(conn, fid)
        if not hcid or hcid == pid:
            continue
        top_t = knights.top_title_of(conn, hcid)
        t_row = (
            q_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top_t})
            if top_t else None
        )
        trk = tier_rank.get(t_row[0] if t_row else "", 0)
        resides = 1 if household_roles.fort_of(conn, hcid) == fid else 0
        npc_forts.append(((-resides, -trk, fid), fid, hcid))
    npc_forts.sort()
    check("substrate: at least two NPC forts exist", len(npc_forts) >= 2, f"count={len(npc_forts)}")
    fort_A, host_A = npc_forts[0][1], npc_forts[0][2]
    fort_B, _host_B = npc_forts[1][1], npc_forts[1][2]

    town_row = q_one(
        conn,
        "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
        "RETURN l.id ORDER BY l.id LIMIT 1",
    )
    town_id = town_row[0] if town_row else ""
    check("substrate: town destination exists", bool(town_id), f"town_id={town_id!r}")

    tick_engine._save_journeys([])
    move_engine.place_player(home_fort)

    # ------------------------------------------------------------------
    # P1: BUBBLE_FORT & foreign castle pump scope
    # ------------------------------------------------------------------
    room_row = q_one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
        {"f": fort_B},
    )
    if not room_row:
        # Build fort_B's rooms while holding _ambient_busy so warm_fort_async
        # cannot spawn a background materialize_cast job on our Kuzu handle.
        prev_busy = tick_engine._ambient_busy
        tick_engine._ambient_busy = True
        try:
            generate_on_demand.ensure_poi_structures(conn, fort_B)
        finally:
            tick_engine._ambient_busy = prev_busy
        room_row = q_one(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"f": fort_B},
        )
    room_B = room_row[0] if room_row else fort_B
    drama_engine.BUBBLE_FORT["id"] = ""
    conn.execute(
        "MATCH (c:Character {id: $p})-[rel:LOCATED_IN]->(:LocationNode) DELETE rel",
        {"p": pid},
    )
    conn.execute(
        "MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"p": pid, "l": room_B},
    )
    main.character_locations[pid] = room_B

    resolved_fort = tick_engine._player_settlement(main.character_locations)
    check(
        "P1 _player_settlement resolves enclosing foreign NPC Fortification",
        resolved_fort == fort_B,
        f"got {resolved_fort!r}, expected {fort_B!r} (room={room_B!r})",
    )
    tick_engine._schedule_pass(1, [], dispatch_idle=False)
    check(
        "P1 _schedule_pass stamps drama_engine.BUBBLE_FORT['id'] to foreign NPC fort",
        drama_engine.BUBBLE_FORT.get("id") == fort_B,
        f"BUBBLE_FORT={drama_engine.BUBBLE_FORT!r}",
    )
    move_engine.place_player(home_fort)

    # ------------------------------------------------------------------
    # Prepare fort_A cast fixtures for P2–P10 (works on any world)
    # ------------------------------------------------------------------
    today = household_roles._game_date(conn)
    household_generator.ensure_castle_household(conn, fort_A)
    council_engine.ensure_council(conn, host_A)

    # Ensure host_A is resident at fort_A so herald.candidates resolves fort_A
    if household_roles.fort_of(conn, host_A) != fort_A:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $f",
            {"c": host_A, "f": fort_A},
        )
        conn.execute(
            "MATCH (c:Character {id: $c})-[rel:LOCATED_IN]->(:LocationNode) DELETE rel",
            {"c": host_A},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) CREATE (c)-[:LOCATED_IN]->(f)",
            {"c": host_A, "f": fort_A},
        )
        main.character_locations[host_A] = fort_A

    # Ensure a resident steward and at least one non-Steward resident council officer
    # (even on worlds where ruler_ai.court_paused retrenched host_A's court).
    if word.steward_of(conn, fort_A) is None:
        mint_at_fort(
            conn,
            "ch_arrprep_steward",
            "Master Aldhelm",
            placeholder_generator.generate_dob(41, today),
            "Male",
            fort_A,
            ["Resident", "Steward"],
            is_noble=False,
        )
    res_A_now = household_roles._fort_resident_ids(conn, fort_A)
    stew_A_init = word.steward_of(conn, fort_A)
    non_stew_council = [
        r[0] for r in q_rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $h "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
            {"h": host_A},
        )
        if r[0] in res_A_now and r[0] != stew_A_init and r[0] != pid
    ]
    if not non_stew_council:
        chanc_A = mint_at_fort(
            conn,
            "ch_arrprep_chancellor",
            "Father Dunstan",
            placeholder_generator.generate_dob(44, today),
            "Male",
            fort_A,
            ["Resident", "Chancellor"],
            is_noble=True,
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.council_of = $h",
            {"c": chanc_A, "h": host_A},
        )
        res_A_now = household_roles._fort_resident_ids(conn, fort_A)

    # Ensure non-player spouse of host_A (sorted resident-first to match select_key_cast)
    spouses_A = sorted(
        [s for s in household_roles._spouses_of(conn, host_A) if s != pid],
        key=lambda c: (0 if c in res_A_now else 1, c),
    )
    if not spouses_A:
        sp_cid = mint_at_fort(
            conn,
            "ch_arrprep_spouse",
            "Lady Estrid",
            placeholder_generator.generate_dob(27, today),
            "Female",
            fort_A,
            ["Resident", "Consort"],
            is_noble=True,
        )
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
            {"a": host_A, "b": sp_cid},
        )
        spouses_A = [sp_cid]
    spouse_A = spouses_A[0]

    # Ensure non-infant heir of host_A (matching select_key_cast's resident preference)
    top_t_A = knights.top_title_of(conn, host_A)
    law_row = (
        q_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.succession_law", {"t": top_t_A})
        if top_t_A else None
    )
    law_A = (law_row[0] if law_row and law_row[0] else "male_preference_primogeniture")
    heirs_raw = death_engine.line_of_succession(conn, host_A, law_A, cap=3)
    hmap_raw = household_roles._char_map(conn, heirs_raw)
    valid_heirs = [
        h for h in heirs_raw
        if h in hmap_raw
        and not hmap_raw[h]["dead"]
        and "Player" not in (hmap_raw[h]["roles"] or [])
        and not ages.is_infant(household_roles._age_on(hmap_raw[h]["dob"], today))
    ]
    if not valid_heirs:
        if top_t_A and law_A not in ("male_preference_primogeniture", "primogeniture"):
            conn.execute(
                "MATCH (t:TitleNode {id: $t}) SET t.succession_law = 'male_preference_primogeniture'",
                {"t": top_t_A},
            )
        heir_A = mint_at_fort(
            conn,
            "ch_arrprep_heir",
            "Young Oswin",
            placeholder_generator.generate_dob(12, today),
            "Male",
            fort_A,
            ["Resident", "Heir"],
            is_noble=True,
        )
        conn.execute(
            "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
            "CREATE (p)-[:IS_PARENT_OF]->(c), (c)-[:IS_CHILD_OF]->(p)",
            {"p": host_A, "c": heir_A},
        )
    else:
        res_A_heirs = household_roles._fort_resident_ids(conn, fort_A)
        heir_A = next((h for h in valid_heirs if h in res_A_heirs), valid_heirs[0])

    # Ensure an infant child (< 2 yrs) of host_A to verify infant exclusion
    infant_A = mint_at_fort(
        conn,
        "ch_arrprep_infant",
        "Babe Eadgyth",
        today - datetime.timedelta(days=200),
        "Female",
        fort_A,
        ["Resident"],
        is_noble=True,
    )
    if not q_one(
        conn,
        "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id",
        {"p": host_A, "c": infant_A},
    ):
        conn.execute(
            "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
            "CREATE (p)-[:IS_PARENT_OF]->(c), (c)-[:IS_CHILD_OF]->(p)",
            {"p": host_A, "c": infant_A},
        )

    # Ensure a courtier's kin and a low scullion at fort_A to verify exclusion
    courtier_kin_A = mint_at_fort(
        conn,
        "ch_arrprep_ckin",
        "Wulfwynn",
        placeholder_generator.generate_dob(24, today),
        "Female",
        fort_A,
        ["Resident"],
        is_noble=False,
    )
    scullion_A = mint_at_fort(
        conn,
        "ch_arrprep_scullion",
        "Hob Kitchen-Boy",
        placeholder_generator.generate_dob(14, today),
        "Male",
        fort_A,
        ["Resident", "Kitchen Boy"],
        is_noble=False,
    )
    # Ensure at least one strict herald candidate (Courtier) at fort_A
    mint_at_fort(
        conn,
        "ch_arrprep_courtier",
        "Master Gervase",
        placeholder_generator.generate_dob(31, today),
        "Male",
        fort_A,
        ["Resident", "Courtier"],
        is_noble=False,
    )

    def reset_fort_A_thin():
        arrival_prep.cancel_ahead("probe_reset")
        arrival_prep.wait_inflight(5.0)
        res = household_roles._fort_resident_ids(conn, fort_A)
        all_ids = (res | {host_A, spouse_A, heir_A, infant_A, courtier_kin_A, scullion_A}) - {pid}
        set_thin(conn, all_ids, True)

    # ------------------------------------------------------------------
    # P2: Multi-day gate — last day only
    # ------------------------------------------------------------------
    reset_fort_A_thin()
    stub_calls = []

    def fast_stub(live_c, cid):
        stub_calls.append(cid)
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = fast_stub

    j_leg0 = make_v2_journey(pid, home_fort, fort_A, leg_index=0, num_legs=3, trip_id="trip_p2")
    tick_engine._save_journeys([j_leg0])
    out_leg0 = arrival_prep.enrich_ahead(conn, j_leg0)
    check("P2 leg_index=0 of 3 queues nothing", out_leg0 == [], f"got {out_leg0!r}")

    j_leg1 = make_v2_journey(pid, home_fort, fort_A, leg_index=1, num_legs=3, trip_id="trip_p2")
    tick_engine._save_journeys([j_leg1])
    out_leg1 = arrival_prep.enrich_ahead(conn, j_leg1)
    check("P2 leg_index=1 of 3 queues nothing", out_leg1 == [], f"got {out_leg1!r}")
    check("P2 zero enrich calls on earlier legs", stub_calls == [], f"calls={stub_calls!r}")

    j_leg2 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p2")
    out_leg2 = stage_queued_without_thread(conn, pid, host_A, j_leg2)
    check(
        "P2 leg_index=2 of 3 (last day) returns non-empty ordered cids",
        len(out_leg2) >= 5,
        f"got {out_leg2!r}",
    )
    arrival_prep.cancel_ahead("after_p2")

    # ------------------------------------------------------------------
    # P3: Cast offices & priority order
    # ------------------------------------------------------------------
    old_npc_herald = herald.herald_of(conn, host_A)
    if old_npc_herald:
        herald.unseat(conn, host_A, old_npc_herald)
    old_player_herald = herald.herald_of(conn, pid)
    if old_player_herald:
        herald.unseat(conn, pid, old_player_herald)
    reset_fort_A_thin()
    stub_calls.clear()

    j_p3 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p3")
    p3_queued = stage_queued_without_thread(conn, pid, host_A, j_p3)
    seated_herald = herald.herald_of(conn, host_A)
    stew_A = word.steward_of(conn, fort_A)
    council_ids = {
        r[0] for r in q_rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $h "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
            {"h": host_A},
        )
    }

    check("P3 NPC herald minted/seated on unvisited court", bool(seated_herald), f"herald={seated_herald!r}")
    check("P3 never auto-seats a herald for player", herald.herald_of(conn, pid) is None)
    check(
        "P3 priority 0 is host_cid",
        bool(p3_queued) and p3_queued[0] == host_A,
        f"queued={p3_queued!r}, host_A={host_A!r}",
    )
    check(
        "P3 priority 1 is herald/crier",
        len(p3_queued) >= 2 and p3_queued[1] == seated_herald,
        f"queued={p3_queued!r}, herald={seated_herald!r}",
    )
    check(
        "P3 priority 2 is steward",
        len(p3_queued) >= 3 and stew_A in p3_queued[:3],
        f"queued={p3_queued!r}, stew_A={stew_A!r}",
    )
    check("P3 includes host spouse", spouse_A in p3_queued, f"spouse={spouse_A!r}, queued={p3_queued!r}")
    check("P3 includes non-infant heir", heir_A in p3_queued, f"heir={heir_A!r}, queued={p3_queued!r}")
    check(
        "P3 includes resident sworn council officers",
        bool((council_ids - {stew_A}) & set(p3_queued)),
        f"council={council_ids!r}, queued={p3_queued!r}",
    )
    check(
        "P3 capped at MAX_AHEAD_CAST",
        len(p3_queued) <= arrival_prep.MAX_AHEAD_CAST,
        f"len={len(p3_queued)}",
    )
    check("P3 excludes courtiers' kin", courtier_kin_A not in p3_queued)
    check("P3 excludes low scullions", scullion_A not in p3_queued)
    check("P3 excludes infants (age < 2)", infant_A not in p3_queued)
    if old_player_herald:
        herald.seat(conn, pid, old_player_herald)
    arrival_prep.cancel_ahead("after_p3")

    # ------------------------------------------------------------------
    # P4: Background drip via tick_engine.queue_background (5 ms stub)
    # ------------------------------------------------------------------
    reset_fort_A_thin()
    p4_calls = []
    caller_tid = threading.current_thread().ident

    def drip_stub(live_c, cid):
        time.sleep(0.005)
        p4_calls.append((cid, threading.current_thread().ident))
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = drip_stub
    j_p4 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p4")
    tick_engine._save_journeys([j_p4])
    p4_queued = arrival_prep.enrich_ahead(conn, j_p4)
    sync_count = len(p4_calls)
    check(
        "P4 enrich_ahead returns immediately without blocking caller thread",
        len(p4_queued) >= 4 and sync_count < len(p4_queued),
        f"sync_count={sync_count}, total={len(p4_queued)}",
    )
    drained_ok = arrival_prep.wait_drain(10.0)
    check("P4 background drip drained completely", drained_ok)
    check(
        "P4 every queued cid enriched in exact priority order",
        [c for c, _t in p4_calls] == p4_queued,
        f"calls={[c for c, _t in p4_calls]!r} vs queued={p4_queued!r}",
    )
    check(
        "P4 every enrichment ran on background worker thread",
        bool(p4_calls) and all(t != caller_tid for _c, t in p4_calls),
    )
    ph_left = q_rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_placeholder, false) = true "
        "RETURN c.id ORDER BY c.id",
        {"ids": p4_queued},
    )
    check("P4 all queued cids flipped to is_placeholder = false", ph_left == [], f"still_thin={ph_left!r}")

    # ------------------------------------------------------------------
    # P5: Parley deferral via parley_session.defer_while_parley
    # ------------------------------------------------------------------
    reset_fort_A_thin()
    p5_calls = []

    def p5_stub(live_c, cid):
        time.sleep(0.005)
        p5_calls.append(cid)
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = p5_stub
    j_p5 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p5")
    tick_engine._save_journeys([j_p5])
    def_before = parley_session.deferred_count()
    main.active_parley_members = {pid, host_A}
    try:
        p5_queued = arrival_prep.enrich_ahead(conn, j_p5)
        time.sleep(0.04)
        check(
            "P5 _kick parks via parley_session.defer_while_parley while parley is live",
            parley_session.deferred_count() >= max(1, def_before + 1),
            f"deferred_count={parley_session.deferred_count()}",
        )
        check("P5 zero ENRICH_OVERRIDE calls while parley busy", p5_calls == [], f"calls={p5_calls!r}")
    finally:
        main.active_parley_members.clear()

    parley_session.drain_deferred()
    p5_drained = arrival_prep.wait_drain(10.0)
    check("P5 parked queue drains automatically after parley ends", p5_drained and p5_calls == p5_queued,
          f"drained={p5_drained}, calls={p5_calls!r}, expected={p5_queued!r}")

    # ------------------------------------------------------------------
    # P6: Diversion (plan_amend) & cancellation/dissolve abort
    # ------------------------------------------------------------------
    reset_fort_A_thin()
    p6_calls = []
    arrival_prep.ENRICH_OVERRIDE = lambda live_c, cid: p6_calls.append(cid)

    j_p6_a = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p6a")
    p6_queued = stage_queued_without_thread(conn, pid, host_A, j_p6_a)
    check("P6 fort_A initially queued on last day", len(p6_queued) >= 4)

    # Divert GameState.journeys to fort_B on leg_index=0 of 3
    j_p6_b = make_v2_journey(pid, home_fort, fort_B, leg_index=0, num_legs=3, trip_id="trip_p6a")
    tick_engine._save_journeys([j_p6_b])
    check(
        "P6 _still_bound_for(fort_A) is False after diversion to fort_B leg 0/3",
        arrival_prep._still_bound_for(conn, fort_A) is False,
    )
    p6_drained_divert = arrival_prep.drain_sync(conn)
    check(
        "P6 drain_sync enriches zero souls of fort_A after diversion",
        p6_drained_divert == [] and p6_calls == [],
        f"drained={p6_drained_divert!r}, calls={p6_calls!r}",
    )

    # Dissolve journey back at home_fort
    move_engine.place_player(home_fort)
    j_p6_a2 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p6b")
    stage_queued_without_thread(conn, pid, host_A, j_p6_a2)
    j_diss = dict(j_p6_a2, dissolved=True)
    tick_engine._save_journeys([j_diss])
    check(
        "P6 _still_bound_for(fort_A) is False when journey dissolved at home",
        arrival_prep._still_bound_for(conn, fort_A) is False,
    )
    p6_drained_diss = arrival_prep.drain_sync(conn)
    check(
        "P6 drain_sync enriches zero souls of fort_A after dissolve",
        p6_drained_diss == [] and p6_calls == [],
    )

    # ------------------------------------------------------------------
    # P7: Unfinished on arrival continues non-blockingly
    # ------------------------------------------------------------------
    reset_fort_A_thin()
    p7_calls = []

    def p7_stub(live_c, cid):
        p7_calls.append(cid)
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = p7_stub
    j_p7 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p7")
    p7_all = stage_queued_without_thread(conn, pid, host_A, j_p7)
    rem3 = list(p7_all[:3])
    with arrival_prep._LOCK:
        arrival_prep._STATE["queue"] = list(rem3)

    # Simulate arrival at fort_A: journeys cleared, player standing at fort_A
    tick_engine._save_journeys([])
    move_engine.place_player(fort_A)
    main.character_locations[pid] = fort_A
    check(
        "P7 _still_bound_for(fort_A) stays True after player arrives at fort_A",
        arrival_prep._still_bound_for(conn, fort_A) is True,
    )
    arrival_prep._kick(conn)
    p7_ok = arrival_prep.wait_drain(10.0)
    check(
        "P7 remaining 3 queued souls finish draining non-blockingly after arrival",
        p7_ok and p7_calls == rem3,
        f"ok={p7_ok}, calls={p7_calls!r}, expected={rem3!r}",
    )
    move_engine.place_player(home_fort)

    # ------------------------------------------------------------------
    # P8: Homecoming & town destination exclusion
    # ------------------------------------------------------------------
    arrival_prep.cancel_ahead("reset_p8")
    p8_calls = []
    arrival_prep.ENRICH_OVERRIDE = lambda live_c, cid: p8_calls.append(cid)

    j_home = make_v2_journey(pid, fort_A, home_fort, leg_index=0, num_legs=1, trip_id="trip_p8_home")
    tick_engine._save_journeys([j_home])
    check("P8 homecoming enrich_ahead returns []", arrival_prep.enrich_ahead(conn, j_home) == [])

    j_town = make_v2_journey(pid, home_fort, town_id, leg_index=0, num_legs=1, trip_id="trip_p8_town")
    tick_engine._save_journeys([j_town])
    check("P8 town (Settlement/Village) enrich_ahead returns []", arrival_prep.enrich_ahead(conn, j_town) == [])
    check("P8 zero enrich calls for homecoming or town", p8_calls == [])

    # ------------------------------------------------------------------
    # P9: tick_engine._player_arrival -> arrivals.on_player_arrival hook
    # ------------------------------------------------------------------
    arrival_prep.ENRICH_OVERRIDE = None
    trace = []
    orig_gate_welcome = tick_engine._gate_welcome

    def spy_gate_welcome(*a, **kw):
        trace.append(("gate_welcome",))
        return orig_gate_welcome(*a, **kw)

    real_arrivals_mod = None
    try:
        from db import arrivals as _existing_arrivals
        real_arrivals_mod = _existing_arrivals
    except Exception:
        real_arrivals_mod = None

    orig_on_player_arrival = (
        getattr(real_arrivals_mod, "on_player_arrival", None)
        if real_arrivals_mod is not None else None
    )

    def spy_on_player_arrival(c_arg, p_arg, f_arg, now_arg):
        trace.append(("on_player_arrival", c_arg, p_arg, f_arg, now_arg))

    stub_installed = False
    tick_engine._gate_welcome = spy_gate_welcome
    try:
        if real_arrivals_mod is not None:
            real_arrivals_mod.on_player_arrival = spy_on_player_arrival
        else:
            stub_mod = types.ModuleType("db.arrivals")
            stub_mod.on_player_arrival = spy_on_player_arrival
            sys.modules["db.arrivals"] = stub_mod
            setattr(db, "arrivals", stub_mod)
            stub_installed = True

        clk_d, clk_m = tick_engine._game_clock()
        expected_now = (clk_d.toordinal() * 1440 + clk_m) if clk_d else 0
        j_p9 = make_v2_journey(pid, home_fort, fort_A, leg_index=0, num_legs=1, trip_id="trip_p9")
        tick_engine._player_arrival(j_p9, events=[])
    finally:
        tick_engine._gate_welcome = orig_gate_welcome
        if real_arrivals_mod is not None and orig_on_player_arrival is not None:
            real_arrivals_mod.on_player_arrival = orig_on_player_arrival
        if stub_installed:
            sys.modules.pop("db.arrivals", None)
            if hasattr(db, "arrivals"):
                delattr(db, "arrivals")
        move_engine.place_player(home_fort)

    check(
        "P9 on_player_arrival invoked immediately after _gate_welcome",
        [t[0] for t in trace] == ["gate_welcome", "on_player_arrival"],
        f"trace={[t[0] for t in trace]!r}",
    )
    if len(trace) >= 2 and trace[1][0] == "on_player_arrival":
        _tag, c_got, p_got, f_got, now_got = trace[1]
        check(
            "P9 on_player_arrival receives exact (conn, pid, fort_id, now_min)",
            c_got is conn and p_got == pid and f_got == fort_A and now_got == expected_now,
            f"got ({c_got is conn}, {p_got!r}, {f_got!r}, {now_got!r}) vs (True, {pid!r}, {fort_A!r}, {expected_now!r})",
        )
    else:
        check("P9 on_player_arrival receives exact (conn, pid, fort_id, now_min)", False, "hook not called")

    # ------------------------------------------------------------------
    # P10: SOVEREIGN_NO_LLM=1 honesty
    # ------------------------------------------------------------------
    os.environ["SOVEREIGN_NO_LLM"] = "1"
    arrival_prep.ENRICH_OVERRIDE = None
    reset_fort_A_thin()
    j_p10 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p10")
    tick_engine._save_journeys([j_p10])
    threads_before = threading.active_count()
    out_p10 = arrival_prep.enrich_ahead(conn, j_p10)
    threads_after = threading.active_count()
    check("P10 SOVEREIGN_NO_LLM=1 returns [] with ENRICH_OVERRIDE=None", out_p10 == [], f"got {out_p10!r}")
    check(
        "P10 spawns zero threads and leaves queue empty under SOVEREIGN_NO_LLM=1",
        threads_after <= threads_before
        and not arrival_prep._STATE["queue"]
        and not arrival_prep._STATE["inflight_cid"]
        and not tick_engine._ambient_busy,
        f"threads {threads_before}->{threads_after}, state={arrival_prep._STATE!r}",
    )

    # ------------------------------------------------------------------
    # P11: Connection guard & zero raw threading.Timer (Finding #1)
    # ------------------------------------------------------------------
    check(
        "P11 arrival_prep defines no raw threading.Timer state or helper",
        "timer" not in arrival_prep._STATE
        and not hasattr(arrival_prep, "_schedule_timer")
        and not hasattr(arrival_prep, "_cancel_timer_locked"),
        f"state_keys={sorted(arrival_prep._STATE.keys())!r}",
    )

    seen_params = []
    orig_ap_rows = arrival_prep._rows

    def spy_ap_rows(c_arg, q_arg, params=None):
        seen_params.append((q_arg, params))
        return orig_ap_rows(c_arg, q_arg, params)

    arrival_prep._rows = spy_ap_rows
    try:
        arrival_prep._load_journeys_for(conn)
        arrival_prep._still_bound_for(conn, fort_A)
    finally:
        arrival_prep._rows = orig_ap_rows

    check(
        "P11 _load_journeys_for and _still_bound_for pass non-empty params for kuzu_stmt_cache lock",
        bool(seen_params) and all(isinstance(pm, dict) and len(pm) > 0 for _q, pm in seen_params),
        f"seen_params={seen_params!r}",
    )

    reset_fort_A_thin()
    p11_calls = []

    def p11_stub(live_c, cid):
        p11_calls.append(cid)
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = p11_stub
    j_p11 = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p11")
    p11_all = stage_queued_without_thread(conn, pid, host_A, j_p11)
    rem_p11 = list(p11_all[:2])
    with arrival_prep._LOCK:
        arrival_prep._STATE["queue"] = list(rem_p11)

    held_ev = threading.Event()
    rel_ev = threading.Event()

    def hold_road_tick_lock():
        with tick_engine.kuzu_guard():
            held_ev.set()
            rel_ev.wait(5.0)

    t_hold = threading.Thread(target=hold_road_tick_lock, daemon=True)
    t_hold.start()
    kick_queries = []
    try:
        held_ev.wait(2.0)
        def spy_kick_rows(c_arg, q_arg, params=None):
            if threading.current_thread().ident == caller_tid:
                kick_queries.append(q_arg)
            return orig_ap_rows(c_arg, q_arg, params)

        arrival_prep._rows = spy_kick_rows
        try:
            kicked_p11 = arrival_prep._kick(conn)
        finally:
            arrival_prep._rows = orig_ap_rows
        check(
            "P11 _kick enqueues background job with zero Kuzu queries on caller thread",
            kicked_p11 is True and kick_queries == [],
            f"kicked={kicked_p11}, kick_queries={kick_queries!r}",
        )
        time.sleep(0.03)
        check(
            "P11 background worker waits on tick_engine.kuzu_guard() during road-tick lock",
            p11_calls == [],
            f"premature_calls={p11_calls!r}",
        )
    finally:
        rel_ev.set()
        t_hold.join(timeout=2.0)

    p11_drained = arrival_prep.wait_drain(10.0)
    check(
        "P11 background worker drains cleanly after road-tick kuzu_guard releases",
        p11_drained and p11_calls == rem_p11,
        f"drained={p11_drained}, calls={p11_calls!r}, expected={rem_p11!r}",
    )

    # Busy ambient slot resumes via on_slot_free() without threading.Timer
    reset_fort_A_thin()
    p11b_calls = []

    def p11b_stub(live_c, cid):
        p11b_calls.append(cid)
        live_c.execute(
            "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
            {"c": cid},
        )

    arrival_prep.ENRICH_OVERRIDE = p11b_stub
    j_p11b = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p11b")
    p11b_all = stage_queued_without_thread(conn, pid, host_A, j_p11b)
    rem_p11b = list(p11b_all[:2])
    with arrival_prep._LOCK:
        arrival_prep._STATE["queue"] = list(rem_p11b)

    prev_amb = tick_engine._ambient_busy
    tick_engine._ambient_busy = True
    try:
        busy_kick = arrival_prep._kick(conn)
        check("P11 _kick returns False cleanly when ambient slot is busy", busy_kick is False)
    finally:
        tick_engine._ambient_busy = prev_amb
    arrival_prep.on_slot_free()
    p11b_ok = arrival_prep.wait_drain(10.0)
    check(
        "P11 on_slot_free resumes queued drip via queue_background without Timer",
        p11b_ok and p11b_calls == rem_p11b,
        f"ok={p11b_ok}, calls={p11b_calls!r}, expected={rem_p11b!r}",
    )

    # ------------------------------------------------------------------
    # P12: Road death game-over & succession cancellation (Finding #2)
    # ------------------------------------------------------------------
    from db import journey_runtime

    orig_p_row = q_one(
        conn,
        "MATCH (c:Character {id: $p}) RETURN c.roles, coalesce(c.is_dead, false)",
        {"p": pid},
    )
    orig_pid_roles = list((orig_p_row[0] if orig_p_row else None) or ["Player"])
    orig_pid_dead = bool(orig_p_row[1]) if orig_p_row else False
    orig_adv_party = journey_runtime.advance_party

    # P12a: Game-over road death (dead lord retains 'Player' role & undissolved journey)
    reset_fort_A_thin()
    arrival_prep.ENRICH_OVERRIDE = lambda live_c, cid: None
    j_p12_go = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p12_go")
    q_p12_go = stage_queued_without_thread(conn, pid, host_A, j_p12_go)
    check("P12a fort_A queued before road death", len(q_p12_go) >= 4)

    def die_gameover_adv(j, step_m, ev_out, clk_end, conn=None):
        if j.get("is_player"):
            conn.execute("MATCH (c:Character {id: $p}) SET c.is_dead = true", {"p": pid})
        return "riding"

    journey_runtime.advance_party = die_gameover_adv
    try:
        tick_engine._advance_journeys(15, [])
        check(
            "P12a _advance_journeys cancels arrival_prep on road death game-over early return",
            not arrival_prep._STATE["queue"] and arrival_prep._STATE["fort_id"] == "",
            f"state={arrival_prep._STATE!r}",
        )
        check(
            "P12a _still_bound_for is False when player is dead with undissolved journey",
            arrival_prep._still_bound_for(conn, fort_A) is False,
        )
        check(
            "P12a enrich_ahead refuses to queue when player is dead",
            arrival_prep.enrich_ahead(conn, j_p12_go) == [],
        )
    finally:
        journey_runtime.advance_party = orig_adv_party
        conn.execute(
            "MATCH (c:Character {id: $p}) SET c.is_dead = $d, c.roles = $r",
            {"p": pid, "d": orig_pid_dead, "r": orig_pid_roles},
        )

    # P12b: Succession on road to an heir already residing at fort_A
    succ_heir = mint_at_fort(
        conn,
        "ch_arrprep_succ_heir",
        "Lord Osric",
        placeholder_generator.generate_dob(24, today),
        "Male",
        fort_A,
        ["Noble"],
        is_noble=True,
    )
    j_p12_succ = make_v2_journey(pid, home_fort, fort_A, leg_index=2, num_legs=3, trip_id="trip_p12_succ")
    q_p12_succ = stage_queued_without_thread(conn, pid, host_A, j_p12_succ)
    old_trip_key = arrival_prep._STATE["trip_key"]
    check("P12b fort_A queued before succession on road", len(q_p12_succ) >= 4 and old_trip_key.startswith(f"{pid}|"))

    def die_succession_adv(j, step_m, ev_out, clk_end, conn=None):
        if j.get("is_player"):
            stripped = [r for r in orig_pid_roles if r != "Player"]
            conn.execute(
                "MATCH (c:Character {id: $p}) SET c.is_dead = true, c.roles = $r",
                {"p": pid, "r": stripped},
            )
            conn.execute(
                "MATCH (c:Character {id: $h}) SET c.is_dead = false, c.roles = $hr",
                {"h": succ_heir, "hr": ["Noble", "Player"]},
            )
            main.character_locations[succ_heir] = fort_A
            tick_engine._save_journeys([])
        return "riding"

    journey_runtime.advance_party = die_succession_adv
    try:
        tick_engine._advance_journeys(15, [])
        check(
            "P12b _advance_journeys cancels arrival_prep on road death succession early return",
            not arrival_prep._STATE["queue"] and arrival_prep._STATE["fort_id"] == "",
            f"state={arrival_prep._STATE!r}",
        )
        check(
            "P12b _still_bound_for is False after cancel even when new heir stands in fort_A",
            arrival_prep._still_bound_for(conn, fort_A) is False,
        )
        with arrival_prep._LOCK:
            arrival_prep._STATE["trip_key"] = old_trip_key
        check(
            "P12b _still_bound_for rejects dead predecessor trip_key when new heir resides at fort_A",
            arrival_prep._still_bound_for(conn, fort_A) is False,
        )
    finally:
        journey_runtime.advance_party = orig_adv_party
        arrival_prep.cancel_ahead("after_p12")
        arrival_prep.ENRICH_OVERRIDE = None
        conn.execute(
            "MATCH (c:Character {id: $h}) SET c.roles = $hr",
            {"h": succ_heir, "hr": ["Noble"]},
        )
        conn.execute(
            "MATCH (c:Character {id: $p}) SET c.is_dead = $d, c.roles = $r",
            {"p": pid, "d": orig_pid_dead, "r": orig_pid_roles},
        )
        move_engine.place_player(home_fort)

    tick_engine._save_journeys([])
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
