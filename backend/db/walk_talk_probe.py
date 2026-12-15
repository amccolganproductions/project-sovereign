"""
Walk-and-talk CARRY probe (follow overhaul S1+S2) — the per-member law.

The old carry was all-or-nothing AND Room-only: one non-follower in the
circle (or one step into the yard) closed the whole parley and left even
the willing standing. This pins the new law end-to-end through the REAL
move endpoint:

  W1  mixed circle   — the tail is carried, the non-follower is dropped
                       where they stand, the parley walks on (no referee).
  W2  exit rites     — the dropped soul gets a leaver's full bookkeeping
                       (on_parley_exit; summarized while still a member).
  W3  the yard       — an outdoor step carries a tail too (Room-only law
                       is dead).
  W4  the door law   — a barred follower is dropped and their tail ends
                       with the reason on record; the admitted one walks.
  W5  nobody comes   — the walk-out close still fires (referee, mode solo)
                       and no longer leaks the player's whisper toggle.
  W6  the peek       — a no-op move mid-parley closes nothing.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 walk_talk_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(minutes):
    main.conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                      {"t": int(minutes)})


def travel(room_id):
    return main.travel_to_room(main.TravelRequest(room_id=room_id))


def fort_room_chain(fort_id, want=3):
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


def reset_scene(ie, pid, room, members=()):
    """A clean stage: tails cleared, parley set seeded, souls placed."""
    ie._notes.clear()
    main.active_parley_members.clear()
    main.active_parley_members.update({pid, *members})
    main.pending_join_requests.clear()
    main.turns_since_last_speech.clear()
    main.session_history.clear()
    main.witnessed_history.clear()
    main.summarized_characters.clear()
    main.last_reckoned_idx = 0
    main.dev_teleport(room)


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    probe_harness.assert_single_identity()

    from db import drama_engine as de
    from db import idle_engine as ie
    from db import post_engine as pe

    player, _npcs = main.fetch_characters(main.conn)
    pid = player["id"]
    place = pe.place_of_char(main.conn, pid)

    # The stage is the player's own fort — materialized the way first
    # entry does it (move_probe's recipe, unmaterialized worlds included).
    node = main.character_locations.get(pid)
    fort = None
    for _hop in range(8):
        if node is None:
            break
        t = rows("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                 {"id": node})
        if t and t[0][0] == "Fortification":
            fort = node
            break
        up = rows("MATCH (p:LocationNode)-[:CONTAINS]->"
                  "(l:LocationNode {id: $id}) RETURN p.id LIMIT 1",
                  {"id": node})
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
    if structures:
        first = structures[0]
        keep_id = first.get("id") if isinstance(first, dict) else first
        if keep_id:
            import world_api
            world_api.world_building(keep_id)

    chain = fort_room_chain(fort, want=3)
    check("substrate: a 3-room chain exists", bool(chain and len(chain) >= 3))
    if not chain or len(chain) < 3:
        raise SystemExit("no usable room chain — wrong world?")
    R0, R1, R2 = chain[:3]

    roster = de._load_roster(main.conn, fort)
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
    if len(cands) < 2:
        raise SystemExit("probe needs two enriched fort residents")
    a_m, b_m = cands[0], cands[1]
    A, B = a_m["cid"], b_m["cid"]

    set_clock(600)  # midday: no night bars mid-probe

    # THE ROAD OWNS NOBODY HERE. main.follow_request refuses outright while
    # EITHER party is riding a journey — "The road owns my feet today; ask me
    # after" — and it checks `pid in riders` too, so a save where the PLAYER
    # is mid-trip makes every W7 ask fail before it ever reaches the soul's
    # own mind. That refusal is correct behaviour and it is silent (no
    # [follow] print), so the failure reads as "a warm soul refused the walk"
    # and sends you hunting a bug in summons_answer that is not there. It
    # cost a whole session once.
    #
    # The Playwright harness has settleJourney() for exactly this; the
    # headless probes had no equivalent. Ground the world before staging.
    main.conn.execute("MATCH (g:GameState) SET g.journeys = ''")
    try:
        import tick_engine as _te_j
        assert not _te_j._load_journeys(), "the world still holds a journey"
    except ImportError:
        pass

    # The referee and the summarizer are captured for the whole run — the
    # partial carry must NOT summon the referee; the close still must.
    called = {}
    orig_fire = main.fire_reckoning
    orig_sum = main.check_and_summarize_leavers

    def _fake_fire(tag="reckoning", **k):
        called["fire"] = tag

    def _fake_sum(npcs):
        called["sum"] = True
        called["left_still_member"] = B in main.active_parley_members

    main.fire_reckoning = _fake_fire
    main.check_and_summarize_leavers = _fake_sum
    try:
        # --- W1: mixed circle — carry the tail, drop the stander ------------
        called.clear()
        reset_scene(ie, pid, R0, members={A, B})
        main.character_locations[A] = R0
        main.character_locations[B] = R0
        now = de.now_abs(main.conn)
        applied = ie._begin_follow(main.conn, fort, A, a_m["name"],
                                   {"is_player": True, "cid": pid,
                                    "name": "the lord"},
                                   main.character_locations, roster, pid,
                                   [], now, reason="bidden in parley",
                                   on_lost="seek")
        check("W1 substrate: A tails the player",
              applied == "follow:begin" and A in ie.player_tails())
        res = travel(R1)
        check("W1: the parley survives a mixed walk (kept, mode parley)",
              res.get("parley_kept") is True
              and res.get("current_mode") == "parley")
        check("W1: the tail crosses at the player's side",
              main.character_locations.get(A) == R1)
        # The threshold beat (main._threshold_beat): the room the talk walked
        # into is named in the transcript every member reads.
        _r1_row = main.conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": R1})
        _r1_said = main.scene_context.room_phrase(
            _r1_row.get_next()[0] if _r1_row.has_next() else "")
        check(f"W1: the transcript names the room walked into ({_r1_said!r})",
              bool(_r1_said) and any(
                  h[0] != "Narrator" and _r1_said in str(h[1])
                  and str(h[1]).startswith("*")
                  for h in main.session_history))
        check("W1: the follower keeps their seat in the circle",
              A in main.active_parley_members)
        check("W1: the stander is dropped from the circle",
              B not in main.active_parley_members)
        check("W1: the stander keeps their feet (never yanked)",
              main.character_locations.get(B) == R0)
        check("W1: a partial drop summons NO referee",
              called.get("fire") is None)

        # --- W2: the dropped soul gets a leaver's rites ----------------------
        check("W2: leavers head to LTM summarization", called.get("sum") is True)
        check("W2: summarized while still a member (short-history gate)",
              called.get("left_still_member") is True)
        check("W2: on_parley_exit marked the no-boomerang window",
              ie._note(B).get("no_seek_lord_until", 0) > now)

        # --- W3: the yard — an outdoor step carries a tail too ---------------
        called.clear()
        reset_scene(ie, pid, R0, members={A})
        main.character_locations[A] = R0
        now = de.now_abs(main.conn)
        ie._begin_follow(main.conn, fort, A, a_m["name"],
                         {"is_player": True, "cid": pid, "name": "the lord"},
                         main.character_locations, roster, pid, [], now,
                         reason="bidden in parley", on_lost="seek")
        res = travel(fort)
        check("W3: stepping outside keeps the walking parley",
              res.get("parley_kept") is True)
        check("W3: the tail stands in the yard beside the player",
              main.character_locations.get(A) == fort
              and A in main.active_parley_members)

        # --- W4: the door law — barred follower dropped, tail ended ----------
        called.clear()
        reset_scene(ie, pid, R0, members={A, B})
        main.character_locations[A] = R0
        main.character_locations[B] = R0
        now = de.now_abs(main.conn)
        for cid, m_ in ((A, a_m), (B, b_m)):
            ie._begin_follow(main.conn, fort, cid, m_["name"],
                             {"is_player": True, "cid": pid,
                              "name": "the lord"},
                             main.character_locations, roster, pid, [], now,
                             reason="bidden in parley", on_lost="seek")
        check("W4 substrate: both tails armed",
              {A, B} <= ie.player_tails())
        real_door = ie._door_allows
        ie._door_allows = (lambda conn, cid, room, now_min, locations:
                           cid != B)
        try:
            res = travel(R1)
        finally:
            ie._door_allows = real_door
        check("W4: the admitted follower walks, the parley holds",
              res.get("parley_kept") is True
              and main.character_locations.get(A) == R1
              and A in main.active_parley_members)
        check("W4: the barred follower is dropped where they stand",
              B not in main.active_parley_members
              and main.character_locations.get(B) == R0)
        check("W4: the barred tail ends (not left dangling)",
              B not in ie.player_tails())

        # --- W5: nobody comes — the close fires, the whisper toggle resets ---
        called.clear()
        reset_scene(ie, pid, R0, members={A})
        main.character_locations[A] = R0
        main.player_whispering = True
        res = travel(R1)
        check("W5: no follower means the walk-out close (kept=False, solo)",
              res.get("parley_kept") is False
              and res.get("current_mode") == "solo")
        check("W5: the referee is summoned for the walked-off close",
              called.get("fire") == "reckoning/walked-off")
        check("W5: the member roll is cleared",
              len(main.active_parley_members) == 0)
        check("W5: the player's whisper toggle no longer leaks",
              main.player_whispering is False)

        # --- W7: the manual ask — /api/follow/request (understudy path) ------
        # Headless (NO_LLM): the mechanical answer decides, deterministically
        # per (cid, hour). Warm relations must arm the tail; the endpoint is
        # idempotent while it holds; releasing keeps any parley intact.
        called.clear()
        reset_scene(ie, pid, R0, members=set())
        main.character_locations[A] = R0

        def set_rel(tbl, score):
            ab = {"a": A, "b": pid}
            abs_ = {"a": A, "b": pid, "s": int(score)}
            got = rows(f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->"
                       f"(y:Character {{id: $b}}) RETURN r.score", ab)
            if got:
                main.conn.execute(
                    f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->"
                    f"(y:Character {{id: $b}}) SET r.score = $s", abs_)
            else:
                main.conn.execute(
                    f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                    f"CREATE (x)-[r:{tbl} {{score: $s}}]->(y)", abs_)

        for tbl in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
            set_rel(tbl, 80)
        res = main.follow_request(A)
        check("W7: a warm soul accepts the walk (understudy determinism)",
              res.get("accepted") is True)
        check("W7: the tail is armed by the ask", A in ie.player_tails())
        res = main.follow_request(A)
        check("W7: asking again is idempotent (already)",
              res.get("accepted") is True and res.get("already") is True)
        from db import decisions as _dec_w7
        check("W7: the accept is kept in the decision ledger (data, no canned memory)",
              any("follow request answered" in x and "fell in behind" in x
                  for x in _dec_w7.recent(main.conn, A, limit=20, days=30)))

        # W7b — THE USER'S EXACT FLOW: accept OUT of parley, then walk.
        # No parley hook fires here; the tail engine inside the move's own
        # schedule pass must chase them through the door. (Every carry
        # scenario above had a parley open — this combination is the one
        # the first live report broke on.)
        check("W7b substrate: the tail stands armed, no parley members",
              A in ie.player_tails()
              and not (main.active_parley_members - {pid}))
        res = travel(R1)
        check("W7b: the follower crosses on the move's own tick",
              main.character_locations.get(A) == R1)
        res = travel(R2)
        check("W7b: and keeps to the heels through the next door",
              main.character_locations.get(A) == R2)

        # W7c — THE LIVE-REPORTED BREAK: one click, several doors. The
        # player's single move crosses 2+ rooms; the old 1-hop leash judged
        # the trail lost ("I lost him somewhere along the way") and, with
        # the world only ticking while the player acts, the hunt never got
        # a minute to run — the follower just stood there.
        main.dev_teleport(R0)
        main.character_locations[A] = R0
        res = travel(R2)               # R0 -> R2 in ONE move (2 hops)
        check("W7c: a many-door click carries the bidden tail with it",
              main.character_locations.get(A) == R2
              and A in ie.player_tails())

        # W7d — the yard, no parley: the outdoor node is off the Rooms-only
        # door graph, which read as "far" and broke the trail the same way.
        res = travel(fort)
        check("W7d: the step outside keeps the bidden tail at heel",
              main.character_locations.get(A) == fort
              and A in ie.player_tails())

        main.dev_teleport(R0)                 # the later checks stage anew
        main.character_locations[A] = R0

        # W7e — the ✕ (field report #2: "does not stop them"): release ends
        # the tail NOW and tells the parley so the model stops speaking as a
        # follower. A DELIBERATE fresh ask still re-arms at once.
        # RETIRED with the sniffer (2026-10-06: prose never changes the world):
        # the release used to stamp `refollow_grace_until` so the prose-follow
        # sniffer could not re-arm the tail off the model's lingering
        # heel-language, and a check pinned the stamp ("the echo-grace is
        # stamped"). The sniffer and the stamp are gone; the check is retired
        # and the new one below asserts the stamp is NOT written (nothing
        # reads it any more).
        main.active_parley_members.update({pid, A})
        hist_len = len(main.session_history)
        rel = main.follow_release(A)
        now = de.now_abs(main.conn)
        check("W7e: the release lets go at once",
              rel.get("released") is True and A not in ie.player_tails())
        check("W7e: no echo-grace is stamped (retired with the prose-follow "
              "sniffer, which was its only reader)",
              ie._note(A).get("refollow_grace_until") is None)
        check("W7e: the parley hears the counter-beat",
              len(main.session_history) > hist_len
              and "falls back" in main.session_history[-1][1])
        res = main.follow_request(A)
        check("W7e: a deliberate fresh ask re-arms",
              res.get("accepted") is True and A in ie.player_tails())
        main.follow_release(A)
        main.active_parley_members.clear()
        main.session_history.clear()

        # A refusal: hostile relations flip the mechanical answer. A new
        # minute, or the act-memory dedupe (one id per cid+minute) would
        # swallow the refusal's trace under the accept's.
        ie._notes.clear()
        set_clock(de.now_abs(main.conn) % 1440 + 5)
        for tbl in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
            set_rel(tbl, -100)
        res = main.follow_request(A)
        check("W7: a hostile soul refuses, with a line for the note",
              res.get("accepted") is False and bool(res.get("note")))
        check("W7: the refusal leaves no tail", A not in ie.player_tails())
        check("W7: the refusal is kept in the decision ledger",
              any("follow request answered" in x and "answer: refused" in x
                  for x in _dec_w7.recent(main.conn, A, limit=20, days=30)))

        # Out of reach: a soul in another room cannot be bidden.
        ie._notes.clear()
        main.character_locations[A] = R2
        try:
            main.follow_request(A)
            check("W7: asking across rooms is refused (409)", False)
        except Exception as ex:
            check("W7: asking across rooms is refused (409)",
                  "409" in str(getattr(ex, "status_code", "") or str(ex)))
        main.character_locations[A] = R0

        # --- W6: the peek — a no-op move mid-parley closes nothing -----------
        called.clear()
        reset_scene(ie, pid, R0, members={A})
        main.character_locations[A] = R0
        now = de.now_abs(main.conn)
        ie._begin_follow(main.conn, fort, A, a_m["name"],
                         {"is_player": True, "cid": pid, "name": "the lord"},
                         main.character_locations, roster, pid, [], now,
                         reason="bidden in parley", on_lost="seek")
        res = travel(R0)
        check("W6: the no-op peek keeps the scene, nothing fires",
              res.get("noop") is True and res.get("parley_kept") is True
              and A in main.active_parley_members
              and called.get("fire") is None)

        # --- W9: the leader ahead — the hook keeps the walking talk -----------
        # The reverse direction (S6): the NPC leads, the player catches up.
        # The hook must keep a leader ≤1 door apart WITHOUT writing their
        # feet, and part ways (lead ended) when the player walks clean away.
        called.clear()
        reset_scene(ie, pid, R0, members={A})
        main.character_locations[A] = R0
        now = de.now_abs(main.conn)
        applied = ie._begin_lead(main.conn, fort, A, a_m["name"], R2,
                                 "far room", pid, main.character_locations,
                                 now)
        check("W9 substrate: the lead begins", applied == "lead:begin")
        main.character_locations[A] = R1   # they have stepped ahead
        res = travel(R1)                    # the player catches up
        check("W9: catching up to a leader keeps the parley",
              res.get("parley_kept") is True
              and A in main.active_parley_members)
        check("W9: the hook keeps a leader's own feet (R1 or a lead step on)",
              main.character_locations.get(A) in (R1, R2))
        check("W9: no referee on the kept walk", called.get("fire") is None)

        main.character_locations[A] = R2    # the walk is two doors on now
        res = travel(R0)                    # ...and the lord turns his back
        check("W9: walking clean away parts ways (close fires)",
              res.get("parley_kept") is False
              and A not in main.active_parley_members)
        check("W9: the abandoned lead ends", A not in ie.player_leaders())

        # The spoken decline: /api/lead/decline ends it at once.
        ie._notes.clear()
        main.character_locations[A] = R0
        main.dev_teleport(R0)
        ie._begin_lead(main.conn, fort, A, a_m["name"], R2, "far room",
                       pid, main.character_locations, de.now_abs(main.conn))
        r9 = main.lead_decline(A)
        check("W9: declining ends the lead at once",
              r9.get("declined") is True and A not in ie.player_leaders())
        check("W9: declining an ended lead is honest",
              main.lead_decline(A).get("declined") is False)

        # --- W10: the stairs — a floor crossing carries the walk --------------
        # A staircase is only a CONNECTS_TO edge between Rooms of different
        # z_level; the carry must not care. Pinned explicitly because "rooms
        # and floors alike" was the old code's CLAIM while both real roots
        # (arming, all-or-nothing) made it moot in play.
        stair = rows("""
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)
                  -[:CONTAINS]->(a:LocationNode)-[:CONNECTS_TO]->(b:LocationNode)
            WHERE a.type = 'Room' AND b.type = 'Room'
              AND a.z_level <> b.z_level
            RETURN a.id, b.id, a.z_level, b.z_level LIMIT 1""", {"f": fort})
        if stair:
            S0, S1 = stair[0][0], stair[0][1]
            called.clear()
            reset_scene(ie, pid, S0, members={A})
            main.character_locations[A] = S0
            now = de.now_abs(main.conn)
            ie._begin_follow(main.conn, fort, A, a_m["name"],
                             {"is_player": True, "cid": pid,
                              "name": "the lord"},
                             main.character_locations, roster, pid, [], now,
                             reason="bidden in parley", on_lost="seek")
            res = travel(S1)
            check("W10: the stairs carry the walking talk "
                  f"(z {stair[0][2]} -> {stair[0][3]})",
                  res.get("parley_kept") is True
                  and main.character_locations.get(A) == S1
                  and A in main.active_parley_members)
        else:
            print("  (no cross-floor stair pair in this fort — W10 skipped)")

        # --- W8: the NPC-turn door — /api/parley/interject --------------------
        # The lane's LAW is what matters headless. Three modes now: a BARE
        # probe is door-relay only (quiet with nothing queued — the ambient
        # coin and gap are gone); a DELIBERATE yield runs the round (quiet on
        # settle, NEVER a close); an AUTO cut-in plays only a held round whose
        # winner bid a raw 10 with interrupt, and honors the chain cap. A
        # [farewell] in a played turn still closes in full.
        import sys as _sys
        _pt_mod = _sys.modules.get("parley_turn") or __import__("parley_turn")
        called.clear()
        reset_scene(ie, pid, R0, members={A})
        main.character_locations[A] = R0
        main.session_history.append(("the lord", "Walk with me a while."))
        main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")

        # A bare probe with no directed line waiting is quiet — the old
        # ambient lane no longer exists behind it.
        r8 = main.post_parley_interject()
        check("W8: a bare probe with no directed line stays quiet",
              r8.get("spoke") is False and A in main.active_parley_members)

        # The auto lane, held-round law. Hold rounds over the handler's own
        # cast (the scene cast) so the peek's frozensets agree.
        _p_w8, _npcs_w8 = main.fetch_characters(main.conn)
        _npcs_w8 = [n for n in _npcs_w8
                    if not main._sneak_hidden(_p_w8["id"], n["id"])]
        _cast_w8 = [n["id"] for n in _npcs_w8]

        def _hold_w8(bid, raw, interrupt):
            main._hold_pending_bid({
                "winning_id": A, "highest_bid": bid,
                "bids": {A: {"bid": bid, "raw_bid": raw,
                             "interrupt": interrupt, "motive": "w8"}},
                "bidding_prompt": "", "prompts": {}, "settled": False},
                _cast_w8)

        main._walk_talk["auto_chain"] = 0
        _hold_w8(8, 8, False)
        r8 = main.post_parley_interject(main.InterjectRequest(auto=True))
        check("W8: an auto probe refuses a merely-eager winner",
              r8.get("spoke") is False and r8.get("why") == "not_urgent")
        check("W8: ...and leaves the round held for the button",
              main._pending_bid["sel"] is not None)

        # A LADDERED 10 is not urgency: the raw bid is the verdict.
        _hold_w8(10, 6, True)
        r8 = main.post_parley_interject(main.InterjectRequest(auto=True))
        check("W8: a laddered-up 10 does not cut in (raw bid rules)",
              r8.get("spoke") is False and r8.get("why") == "not_urgent")

        # The chain cap refuses a third consecutive cut-in outright.
        main._walk_talk["auto_chain"] = 2
        _hold_w8(10, 10, True)
        r8 = main.post_parley_interject(main.InterjectRequest(auto=True))
        check("W8: the chain cap refuses a third cut-in",
              r8.get("spoke") is False and r8.get("why") == "chain")
        main._walk_talk["auto_chain"] = 0
        main._drop_pending_bid()

        real_sel = _pt_mod.select_speaker
        real_res = _pt_mod.resolve_turn
        try:
            # Settle: nobody has a word — quiet, and the parley LIVES.
            # (Settling is the DELIBERATE mode's business now.)
            _pt_mod.select_speaker = lambda *a, **k: {
                "winning_id": None, "highest_bid": 0, "bids": {},
                "bidding_prompt": "", "prompts": {}, "settled": True}
            r8 = main.post_parley_interject(
                main.InterjectRequest(deliberate=True))
            check("W8: a settled bid stays quiet and closes NOTHING",
                  r8.get("spoke") is False
                  and A in main.active_parley_members
                  and called.get("fire") is None)

            # A word, and a farewell in it: the close is honored in full.
            _pt_mod.select_speaker = lambda *a, **k: {
                "winning_id": A, "highest_bid": 8,
                "bids": {A: {"motive": "a walking word"}},
                "bidding_prompt": "", "prompts": {}, "settled": False}
            # KEEP THIS IN STEP WITH resolve_turn's RETURN (parley_turn.py).
            # A stub that lags the real shape fails as a KeyError swallowed by
            # the endpoint's own try/except — which surfaces as the useless
            # "[interject] failed: 'display_action'" and a bare
            # {"spoke": False}. `display_action` is the name-MASKED action, so
            # a stub carrying only `action` reads as a broken endpoint.
            _fake_turn = {
                "action": "Speaks", "speech": "Here we part, my lord.",
                "display_action": "Speaks",
                "display_speech": "Here we part, my lord.",
                "move_to": "none", "leave_room": False, "emote": None,
                "roll": None, "actions": [], "deep_prompt": "",
                "thought": "", "end_parley_requested": True,
                "is_new_joiner": False, "roster_events": []}
            _pt_mod.resolve_turn = lambda *a, **k: dict(_fake_turn)
            main.player_whispering = True
            r8 = main.post_parley_interject(
                main.InterjectRequest(deliberate=True))
            check("W8: a spoken beat returns the turn",
                  r8.get("spoke") is True
                  and (r8.get("turn") or {}).get("winner_id") == A)
            check("W8: the farewell in it is honored (ended, mode solo)",
                  r8.get("ended") is True
                  and len(main.active_parley_members) == 0
                  and called.get("fire") == "reckoning/farewell")
            check("W8: the close clears the whisper toggle",
                  main.player_whispering is False)

            # G#21: the lane's reply is finalised by the SAME code as /api/chat's
            # (main._settle_turn_fade): an accepted reach fades the hour, his
            # body's place and the verdict ride out; a lord's banner ask he has
            # not yet sent is never settled by a turn he did not speak.
            from db import fade_flow as _ff_w
            _real_acc = _ff_w.on_accepted
            _acc_calls = []
            _ff_w.on_accepted = lambda m, c, ai, pl, cid, verb, force=False: (
                _acc_calls.append((cid, verb)) or {
                    "fade": {"passage": "An hour passes.", "minutes": 60},
                    "world": {"date": main.conn.execute(
                        "MATCH (g:GameState) RETURN g.current_date"
                    ).get_next()[0], "time": 9 * 60, "events": ["w8 hour"]}})
            try:
                def _reopen():
                    reset_scene(ie, pid, R0, members={A})
                    main.character_locations[A] = R0
                    main.session_history.append(("the lord", "Stay."))
                    main.conn.execute(
                        "MATCH (g:GameState) SET g.current_mode = 'parley'")
                _reopen()
                _act_w = {"ok": True, "act": "lie", "narration": "You lie down."}
                _pt_mod.resolve_turn = lambda *a, **k: dict(
                    _fake_turn, end_parley_requested=False,
                    reach_verdict={"verb": "be_intimate", "target_cid": A,
                                   "outcome": "accepted", "line": "Yes."},
                    player_act=_act_w)
                r8 = main.post_parley_interject(
                    main.InterjectRequest(deliberate=True))
                check("W8 (G#21): an accepted reach on the lane fades the hour",
                      r8.get("spoke") is True and _acc_calls == [(A, "be_intimate")]
                      and (r8.get("fade") or {}).get("phase") == "after"
                      and r8.get("current_time") and (r8.get("world") or {})
                      .get("events") == ["w8 hour"], str(r8)[:300])
                check("W8 (G#21): ...his body's place and the verdict ride out",
                      r8.get("act") == _act_w and any(
                          v.get("outcome") == "accepted"
                          for v in (r8.get("verdicts") or [])), str(r8)[:300])
                _reopen()
                _acc_calls.clear()
                _ff_w._pending[pid] = {"partner": A, "stage": "asking",
                                       "at": de.now_abs(main.conn)}
                _pt_mod.resolve_turn = lambda *a, **k: dict(
                    _fake_turn, end_parley_requested=False)
                r8 = main.post_parley_interject(
                    main.InterjectRequest(deliberate=True))
                check("W8 (G#21): a plain turn fades nothing and is clockless",
                      r8.get("spoke") is True and not r8.get("fade")
                      and "current_time" not in r8 and not _acc_calls,
                      str(r8)[:300])
                check("W8 (G#21): ...and leaves the lord's unsent ask standing",
                      bool(_ff_w.asking_for(pid, A)))
            finally:
                _ff_w.on_accepted = _real_acc
                _ff_w._pending.pop(pid, None)
                main.active_parley_members.clear()
        finally:
            _pt_mod.select_speaker = real_sel
            _pt_mod.resolve_turn = real_res
    finally:
        main.fire_reckoning = orig_fire
        main.check_and_summarize_leavers = orig_sum
        main.active_parley_members.clear()
        ie._notes.clear()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
