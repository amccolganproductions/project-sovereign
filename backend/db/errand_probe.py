"""
Headless pages-&-errands probe (travel epic M5) — the page, end to end.

Asserts what no screenshot can:
  1. THE PAGE     — ensure_page mints a bound page (serves_cid), idempotent,
                    deterministic; KNOWS_NAME both ways + HAS_MET; the tier
                    quota never minted or duplicates one; the @family
                    schedule shadows the family's rooms and sleeps at night.
  2. FETCH        — hunt → summons → PRIORITY in-character decision (never a
                    dice roll: understudy under NO_LLM) → accepted soul
                    tails the page home (M4) → the report lands, with
                    memories on both sides.
  3. REFUSAL      — a hostile soul refuses; the page carries it home; the
                    principal takes the shade (OPINION -8) and an urgent
                    next turn (the emergent chain's fuse).
  4. WORD         — deliver_word speaks the line into the target's memory
                    and reports home.
  5. REMINDER     — check_pending_trip sends the PAGE, not a toast; a busy
                    or missing page means the word silently lapses.
  6. COMMANDS     — the API validations hold (bad target, busy page).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\errand_probe.py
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
                        or os.path.dirname(__file__), "errand_probe_tmp")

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


def open_world(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def close_world(db, conn):
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def wire(conn):
    import tick_engine
    from db import errand_engine
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    errand_engine.configure(conn)
    errand_engine._errands.clear()
    return locations


def world_ids(conn):
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id")[0][0]
    from db import post_engine as pe
    return pid, pe.place_of_char(conn, pid)


def set_clock(conn, minutes):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minutes)})


def fort_room_chain(conn, fort_id, want=3):
    from db import sneak_state
    room_rows = rows(conn, """
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort_id})
    all_rooms = {r[0] for r in room_rows}
    for start in sorted(all_rooms):
        parent = {start: None}
        frontier = [start]
        far = start
        while frontier:
            nxt = []
            for r in frontier:
                for adj in sneak_state._adjacent_rooms(conn, r):
                    if adj in parent or adj not in all_rooms:
                        continue
                    parent[adj] = r
                    nxt.append(adj)
                    far = adj
            frontier = nxt
        chain = [far]
        while parent[chain[-1]] is not None:
            chain.append(parent[chain[-1]])
        chain.reverse()
        if len(chain) >= want:
            return chain
    return None


def memories_of(conn, cid):
    return [str(r[0]) for r in rows(
        conn,
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "RETURN m.subjective_summary", {"id": cid}) if r[0]]


def pump_minutes(conn, ie, fort, locations, roster, pid, base_min, count,
                 events=None):
    """Advance the world one game-minute at a time through the real pump."""
    evs = events if events is not None else []
    for i in range(count):
        set_clock(conn, (base_min + i + 1) % 1440)
        ie.pump(conn, fort, locations, roster, pid, evs, None, dispatch=True)
    return evs


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("errand"))
    try:
        locations = wire(conn)
        from db import drama_engine as de
        from db import idle_engine as ie
        from db import errand_engine as ee
        from db.household_generator import (
            ensure_castle_household, ensure_page, page_of, role_key_of)
        from db.schedule_model import castle_activity, family_hour

        pid, fort = world_ids(conn)
        roster = de._load_roster(conn, fort)
        chain = fort_room_chain(conn, fort, want=3)
        R0, R1 = chain[0], chain[1]

        # --- 1. THE PAGE ----------------------------------------------------
        pg = ensure_page(conn, fort, pid)
        check("page: ensure_page mints the lord's page", bool(pg))
        check("page: idempotent (same cid the second time)",
              ensure_page(conn, fort, pid) == pg)
        check("page: bound by serves_cid",
              page_of(conn, pid) == pg)
        prow = rows(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, c.roles, c.gender", {"id": pg})[0]
        pg_name, pg_roles = prow[0], prow[1] or []
        check("page: carries the Page/Handmaid role",
              role_key_of(pg_roles) in ("page", "handmaid"))
        check("page: KNOWS_NAME runs both ways", bool(rows(
            conn, "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->"
                  "(b:Character {id: $b}) RETURN 1", {"a": pid, "b": pg}))
              and bool(rows(
                  conn, "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->"
                        "(b:Character {id: $b}) RETURN 1",
                  {"a": pg, "b": pid})))
        check("page: HAS_MET seeded", bool(rows(
            conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-"
                  "(b:Character {id: $b}) RETURN 1", {"a": pg, "b": pid})))
        before = len(rows(conn, "MATCH (c:Character) WHERE c.serves_cid = $s "
                                "RETURN c.id", {"s": pid}))
        ensure_castle_household(conn, fort)
        after = len(rows(conn, "MATCH (c:Character) WHERE c.serves_cid = $s "
                               "RETURN c.id", {"s": pid}))
        check("page: the tier quota neither minted nor duplicated one",
              before == 1 and after == 1)
        role_13, act_13 = castle_activity(role_key_of(pg_roles), pg,
                                          "1066-04-20", 13)
        fam_13, _ = family_hour(13)
        check("page: @family schedule shadows the family's rooms",
              role_13 == fam_13 and "Attending" in act_13)
        role_23, act_23 = castle_activity(role_key_of(pg_roles), pg,
                                          "1066-04-20", 23)
        check("page: sleeps by night", role_23 == "@bed")

        roster = de._load_roster(conn, fort)  # the page joins the roster
        rmap = {m["cid"]: m for m in roster}
        check("page: stands on the fort roster", pg in rmap)

        # A target: any enriched resident who is not the player or the page.
        cands = [m for m in roster
                 if not m.get("is_placeholder") and m["cid"] not in (pid, pg)
                 and not m.get("is_player")]
        cands.sort(key=lambda m: m["cid"])
        T1, T2, N = cands[0], cands[1], cands[2]

        # --- 2. FETCH, accepted ----------------------------------------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 600)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = R1
        ie._note_sighting(pg, T1["cid"], R1, now)   # the page saw them go by
        ie._note_sighting(pg, pid, R0, now)          # and knows his lord's room
        # Warm regard: the understudy's summons answer must come out YES.
        de._bump_edge(conn, T1["cid"], pid, "OPINION_OF", 200)
        de._bump_edge(conn, T1["cid"], pid, "TRUST_OF", 200)
        de._bump_edge(conn, T1["cid"], pid, "FEAR_OF", 200)

        lord_room_name = rows(conn, "MATCH (l:LocationNode {id: $id}) "
                                    "RETURN l.name", {"id": R0})[0][0]
        check("fetch: the summons opening names the lord's true room",
              lord_room_name in ee._summons_opening(conn, "the lord",
                                                    {pid: R0}, pid))
        rec = ee.start_fetch(conn, fort, pg, pg_name, pid, "the lord",
                             T1["cid"], T1["name"], locations, roster, pid,
                             [], now)
        check("fetch: the errand stands", rec["stage"] == "hunt")
        check("fetch: the page is engaged", ee.page_engaged(pg))
        check("fetch: the page left at once, not on the next tick",
              locations.get(pg) == R1)

        events = pump_minutes(conn, ie, fort, locations, roster, pid, 600, 8)
        check("fetch: the summoned soul answered and the party walks "
              "(lead stage reached)",
              rec["stage"] in ("lead", "done"))
        check("fetch: the answer was an acceptance",
              rec["outcome"] in ("accepted", "strayed"))
        events = pump_minutes(conn, ie, fort, locations, roster, pid, 608, 10,
                              events)
        check("fetch: the errand completed", rec["stage"] == "done")
        check("fetch: accepted and delivered", rec["outcome"] == "accepted")
        check("fetch: the target stands with the principal",
              locations.get(T1["cid"]) == locations.get(pg) == R0)
        mems = " | ".join(memories_of(conn, T1["cid"]))
        _dec_go = rows(conn, "MATCH (x:Decision {cid: $c, kind: 'summons_answered'}) "
                             "RETURN x.data", {"c": T1["cid"]})
        check("fetch: the summoned soul's going is a ledger DECISION (data, no canned memory)",
              any('"answer": "went"' in str(r[0]) for r in _dec_go))
        pmems = " | ".join(memories_of(conn, pid))
        check("fetch: the principal remembers the fetch",
              "fetched" in pmems.lower())
        check("fetch: the page is free again", not ee.page_engaged(pg))
        from db import order_engine as oe
        check("fetch: acceptance leaves a goto-order to the lord's room",
              (oe._load(conn).get(T1["cid"]) or {}).get("room") == R0)

        # --- 3. FETCH, refused (NPC principal → the shade lands) -------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 700)
        now = de.now_abs(conn)
        # Only the LORD's own page waits for his appointment (user 10-31): an
        # NPC noble of his court still has one minted lazily.
        pg2 = ensure_page(conn, fort, N["cid"])
        check("refusal: an NPC noble's page materializes lazily", bool(pg2))
        roster = de._load_roster(conn, fort)
        rmap = {m["cid"]: m for m in roster}
        pg2_name = rmap[pg2]["name"]
        locations[pid] = chain[2]
        locations[N["cid"]] = R0
        locations[pg2] = R0
        locations[T2["cid"]] = R1
        ie._note_sighting(pg2, T2["cid"], R1, now)
        ie._note_sighting(pg2, N["cid"], R0, now)
        de._bump_edge(conn, T2["cid"], N["cid"], "OPINION_OF", -200)
        de._bump_edge(conn, T2["cid"], N["cid"], "TRUST_OF", -200)
        de._bump_edge(conn, T2["cid"], N["cid"], "FEAR_OF", -200)
        op_before = ie._rel_score(conn, N["cid"], T2["cid"], "OPINION_OF")

        rec2 = ee.start_fetch(conn, fort, pg2, pg2_name, N["cid"], N["name"],
                              T2["cid"], T2["name"], locations, roster, pid,
                              [], now)
        pump_minutes(conn, ie, fort, locations, roster, pid, 700, 14)
        check("refusal: the errand completed", rec2["stage"] == "done")
        check("refusal: the answer was NO", rec2["outcome"] == "refused")
        op_after = ie._rel_score(conn, N["cid"], T2["cid"], "OPINION_OF")
        check("refusal: the shade lands on the principal's regard",
              op_after == op_before - 8)
        check("refusal: the principal's next turn is urgent",
              (ie._notes.get(N["cid"]) or {}).get("urge", 0) >= 5)
        tmems = " | ".join(memories_of(conn, T2["cid"]))
        _dec_no = rows(conn, "MATCH (x:Decision {cid: $c, kind: 'summons_answered'}) "
                             "RETURN x.data", {"c": T2["cid"]})
        check("refusal: the refuser's refusal is a ledger DECISION",
              any('"answer": "refused"' in str(r[0]) for r in _dec_no))
        nmems = " | ".join(memories_of(conn, N["cid"]))
        check("refusal: the principal heard of it",
              "refused the summons" in nmems.lower())

        # --- 4. WORD ----------------------------------------------------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 800)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = R1
        ie._note_sighting(pg, T1["cid"], R1, now)
        ie._note_sighting(pg, pid, R0, now)
        line = "Come hunting at first light; bring your bow."
        rec3 = ee.start_word(conn, fort, pg, pg_name, pid, "the lord",
                             T1["cid"], T1["name"], line, locations, roster,
                             pid, [], now)
        pump_minutes(conn, ie, fort, locations, roster, pid, 800, 12)
        check("word: the errand completed", rec3["stage"] == "done")
        check("word: delivered", rec3["outcome"] == "delivered")
        tmems = " | ".join(memories_of(conn, T1["cid"]))
        check("word: the line lives in the target's memory", line in tmems)
        pmems = " | ".join(memories_of(conn, pid))
        check("word: the principal remembers sending it",
              "carried word" in pmems.lower())

        # --- 5. THE REMINDER (the toast is dead; long live the page) ----------
        import player_api
        import travel_api
        player_api.configure(conn, None, get_room=locations.get,
                             set_room=locations.__setitem__)
        travel_api.configure(conn, None, set_room=locations.__setitem__,
                             enrich=lambda cid: None)
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 900)
        now = de.now_abs(conn)
        locations[pid] = R0
        # TWO rooms away, not one. This fixture predates `8b15228`, which gave
        # page_reminder an `_instant_first_step` so the page could reach a lord
        # who was standing still and buying no minutes. From one room away that
        # instant step now ARRIVES: `_finish_found` pops the search note before
        # a single assertion below can look at it, and all four went red — the
        # feature was fine, the setup had stopped exercising it.
        locations[pg] = chain[2]
        ie._note_sighting(pg, pid, R0, now)
        travel_api._save_pending({
            "row": {"char_id": pid, "to": "loc_x", "party":
                    {"companions": [], "guards": []}},
            "trip_id": "probe_trip", "to_name": "Testford",
            "depart_at": now - 5, "created_at": now - 60,
            "muster": {"name": "the courtyard", "node": R0, "kind": "room"},
            "reminded": False, "gold_cost": 0, "eta_days": 1,
            "secret": False})
        events = []
        travel_api.check_pending_trip(events)
        check("reminder: no toast line rides the feed",
              not any("Your party is mustered" in e for e in events))
        check("reminder: the page takes up the walk instead",
              bool((ie._notes.get(pg) or {}).get("search")))
        srch = (ie._notes.get(pg) or {}).get("search") or {}
        check("reminder: the page seeks the lord himself",
              srch.get("is_player") is True)
        # No canned words (2026-09-23): the call rides as the FACT (`why`)
        # and the opening writer puts it in the page's own mouth.
        check("reminder: the muster call rides as the fact, not as words",
              "mustered" in (srch.get("why") or "")
              and not srch.get("opening"))
        p_after = travel_api._load_pending()
        check("reminder: marked reminded either way",
              p_after and p_after.get("reminded") is True)

        # Busy page → the word silently lapses.
        p_after["reminded"] = False
        travel_api._save_pending(p_after)
        events2 = []
        travel_api.check_pending_trip(events2)   # page still mid-search: busy
        check("reminder: a busy page means NO reminder at all",
              not events2 and bool((ie._notes.get(pg) or {}).get("search")))
        travel_api._save_pending(None)

        # --- 5b. THE MUSTER GATHERS ON THE PULSE (2026-09-23) -----------------
        # The playtest: the party only came when the lord clicked "A minute" —
        # the gathering ran on the GAME clock alone. Now idle_pulse runs
        # travel_api.pulse_gather before the pump: a walker sets out and steps
        # a room a pulse, a soul no walk can bring arrives on a 2..6-pulse
        # deadline, and not one game minute passes.
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 900)
        now = de.now_abs(conn)
        locations[pid] = R0
        _cast = [m["cid"] for m in sorted(roster, key=lambda m: m["cid"])
                 if m["cid"] not in (pid, pg) and not ie.is_infant(m.get("age"))]
        WALKER, STRAY = _cast[0], _cast[1]
        locations[WALKER] = chain[2]            # two rooms from the muster
        # STRAY has no live place at all: no walk can bring her.
        travel_api._save_pending({
            "row": {"char_id": pid, "to": "loc_x", "party":
                    {"companions": [], "guards": [WALKER, STRAY]}},
            "trip_id": "probe_pulse_muster", "to_name": "Testford",
            "depart_at": now, "created_at": now - 60,
            "muster": {"name": "the courtyard", "node": R0, "kind": "room"},
            "reminded": True, "gold_cost": 0, "eta_days": 1,
            "secret": False})
        moved = travel_api.pulse_gather()
        g_walk = (ie._notes.get(WALKER) or {}).get("goto") or {}
        check("muster pulse: the gathering sets the walker out on a pulse",
              moved and g_walk.get("dest") == R0)
        check("muster pulse: her first step is re-armed (the doorway)",
              g_walk.get("last_step_min") == now - 1
              and g_walk.get("last_step_tick") == ie._pulse_tick["n"] - 1)
        check("muster pulse: where she came from is stamped (a Structure)",
              bool(travel_api.muster_came_from().get(WALKER)))
        check("muster pulse: the stray is not placed on the first pass",
              locations.get(STRAY) != R0)
        walk_trail, stray_at = [locations.get(WALKER)], None
        for i in range(1, 9):
            travel_api.pulse_gather()
            ie.pump(conn, fort, locations, roster, pid, [], None,
                    dispatch=False)
            if locations.get(WALKER) != walk_trail[-1]:
                walk_trail.append(locations.get(WALKER))
            if stray_at is None and locations.get(STRAY) == R0:
                stray_at = i
        check("muster pulse: the walker crosses the keep a room at a time",
              walk_trail == [chain[2], chain[1], R0])
        # Armed on the first pass above; pass i reads the pulse count as it
        # stood after i-1 pumps, so a 2..6-pulse deadline lands on pass 3..7.
        check("muster pulse: the stray arrives on the pulse deadline (2..6)",
              stray_at is not None and 3 <= stray_at <= 7)
        check("muster pulse: not one game minute passed",
              de.now_abs(conn) == now)
        travel_api._save_pending(None)

        # --- 6. COMMAND VALIDATIONS -------------------------------------------
        from fastapi import HTTPException
        from db.errand_engine import FetchBody, errand_fetch
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1000)
        locations[pid] = R0
        locations[pg] = R0
        code = None
        try:
            errand_fetch(FetchBody(target_cid=pid))
        except HTTPException as e:
            code = e.status_code
        check("commands: fetching yourself is refused (422)", code == 422)
        code = None
        try:
            errand_fetch(FetchBody(target_cid="ch_nobody"))
        except HTTPException as e:
            code = e.status_code
        check("commands: an absent target is refused (409)", code == 409)
        # A live errand makes the page busy.
        now = de.now_abs(conn)
        locations[T1["cid"]] = R1
        ie._note_sighting(pg, T1["cid"], R1, now)
        ee.start_fetch(conn, fort, pg, pg_name, pid, "the lord", T1["cid"],
                       T1["name"], locations, roster, pid, [], now)
        code = None
        try:
            errand_fetch(FetchBody(target_cid=T2["cid"]))
        except HTTPException as e:
            code = e.status_code
        check("commands: a busy page is refused (409)", code == 409)
        # The instant first step makes this fetch REAL (the page walks and
        # opens an errand scene at once) — run it to completion so the
        # lingering scene cannot eat the next scenario's pump budget.
        pump_minutes(conn, ie, fort, locations, roster, pid, 1000, 15)

        # --- 7. RIDE INVITES (travel epic M6) ---------------------------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1100)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[T1["cid"]] = R0
        locations[T2["cid"]] = R0
        # T1 is warm toward the player (scenario 2); T2 turns cold now.
        de._bump_edge(conn, T2["cid"], pid, "OPINION_OF", -200)
        de._bump_edge(conn, T2["cid"], pid, "TRUST_OF", -200)
        de._bump_edge(conn, T2["cid"], pid, "FEAR_OF", -200)
        travel_api._save_pending({
            "row": {"char_id": pid, "char_name": "the lord", "to": "loc_x",
                    "party": {"companions": [T1["cid"], T2["cid"]],
                              "guards": []}},
            "trip_id": "probe_ride", "to_name": "Testford",
            "depart_at": now + 600, "created_at": now,
            "muster": {"name": "the courtyard", "node": R0, "kind": "room"},
            "reminded": True, "gold_cost": 0, "eta_days": 2,
            "secret": False})
        n_inv = travel_api.invite_riders()
        check("ride: both companions were asked", n_inv == 2)
        check("ride: the asks ride the summons lane (kind=ride)",
              ((ie._notes.get(T1["cid"]) or {}).get("summons") or {})
              .get("kind") == "ride"
              and ((ie._notes.get(T2["cid"]) or {}).get("summons") or {})
              .get("kind") == "ride")
        events = []
        for i in range(2):  # the lane answers one soul per pump
            set_clock(conn, 1101 + i)
            ie.pump(conn, fort, locations, roster, pid, events, None,
                    dispatch=True)
        p_now = travel_api._load_pending()
        comps_now = p_now["row"]["party"]["companions"]
        check("ride: the warm heart rides", T1["cid"] in comps_now)
        check("ride: the cold heart begs off (pruned from the party)",
              T2["cid"] not in comps_now)
        check("ride: the answers are recorded",
              (p_now.get("answers") or {}).get(T1["cid"]) == "yes"
              and (p_now.get("answers") or {}).get(T2["cid"]) == "no")
        # 2026-09-23: the answers come IN PERSON, never as a toast. The feed
        # used to name both ("will ride with you" / "begs off the journey")
        # the instant each soul decided, from wherever she stood — the lord
        # could not have known. A yes is heard when she reaches the muster; a
        # no when her runner does.
        check("ride: no answer reaches the feed (it comes in person)",
              not any("begs off" in e or "will ride with you" in e
                      for e in events))
        check("ride: the understudy puts no canned words in her mouth",
              not (p_now.get("answer_lines") or {}).get(T1["cid"]))
        _dec = (p_now.get("declined") or {}).get(T2["cid"]) or {}
        check("ride: the decliner is recorded for her runner (word_at_min, "
              "at least two rooms' walk)",
              int(_dec.get("word_at_min") or 0) >= now + 2
              and int(_dec.get("hops") or 0) >= 2)
        _st = {c: s for c, _g, s, _l in travel_api._muster_states(p_now)}
        check("ride: until her word comes she still reads as sent for",
              _st.get(T2["cid"]) == "awaiting")
        ie._pulse_tick["n"] += int(_dec.get("hops") or 2)
        _st2 = {c: (s, ln) for c, _g, s, ln
                in travel_api._muster_states(travel_api._load_pending())}
        check("ride: once the runner is in, she has begged off (pulses alone "
              "bring the word; no clock moved)",
              (_st2.get(T2["cid"]) or (None,))[0] == "declined")

        # Set-out force-resolution: the undecided answer NOW, decliners stay.
        p2 = travel_api._load_pending()
        p2["answers"] = {}
        p2["row"]["party"]["companions"] = [T1["cid"], T2["cid"]]
        pruned = travel_api._resolve_ride_answers(p2, p2["row"], pid)
        check("ride: set-out resolves the undecided (the warm ride)",
              T1["cid"] in p2["row"]["party"]["companions"])
        check("ride: set-out prunes the unwilling", T2["cid"] in pruned)

        # Cancel withdraws any open invitation.
        travel_api._save_pending(p2)
        ie._note(T1["cid"])["summons"] = {"kind": "ride"}
        travel_api.travel_pending_cancel()
        check("ride: cancel withdraws the invitation",
              not (ie._notes.get(T1["cid"]) or {}).get("summons"))
        check("ride: the shared answer brain is deterministic",
              ie.summons_answer({"opinion": 100, "trust": 100, "fear": 100},
                                T1["cid"], "x")
              and not ie.summons_answer({"opinion": -100, "trust": -100,
                                         "fear": -100}, T2["cid"], "x"))

        # --- 8. THE ROAD SHARED (travel M6: a departing guest asks) ------------
        from db import noble_travel as nt
        from db.travel_routing import RouteEngine
        engine = RouteEngine(conn)
        nt.configure(conn, engine)
        travel_api.configure(conn, engine, set_room=locations.__setitem__,
                             enrich=lambda cid: None)
        ie._notes.clear()
        ee._errands.clear()
        nt.clear_invite()
        travel_api._save_pending(None)
        set_clock(conn, 600)
        now = de.now_abs(conn)
        today = de.date_of_abs(now).toordinal()

        guest = None
        for gcid, gname, gtier in sorted(nt._rulers(), key=lambda r: r[0]):
            gf = nt._fort_of(gcid)
            if gf and gf != fort:
                guest = (gcid, gname, gtier, gf)
                break
        check("invite: a foreign ruler with a home fort exists",
              guest is not None)
        keep = nt._keep_structure(fort)
        nt._place(guest[0], keep or fort)   # the guest stays under this roof
        nt._save_visits([
            {"leader": guest[0], "name": guest[1], "tier": guest[2],
             "reason": "visit_kin", "home": guest[3], "dest": fort,
             "host": pid, "stay_days": 2, "guards": [], "companions": [],
             "home_locs": {}, "beds": {}, "arrive_day": today - 2,
             "depart_day": today}])
        locations.clear()
        locations[pid] = R0
        locations[guest[0]] = R1
        nt.INVITE_CHANCE = 100
        nt._set_cursor_day(today - 1)
        events = []
        nt.daily_pass(today, events)
        inv = nt.pending_invite()
        check("invite: the guest holds a day and asks",
              inv is not None and inv["leader"] == guest[0])
        vv = nt._load_visits()
        check("invite: their departure waits a day",
              bool(vv) and vv[0].get("depart_day") == today + 1
              and vv[0].get("invited") is True)
        check("invite: the ask is spoken in person (the guest seeks you)",
              bool((ie._notes.get(guest[0]) or {}).get("search")))
        # No toast (2026-09-23): the guest's walk-up above IS the word.
        check("invite: no toast rides the feed",
              not any("company on the road" in e for e in events))

        # Beg off: the shade lands and their next turn comes hot.
        op_b = ie._rel_score(conn, guest[0], pid, "OPINION_OF")
        r = travel_api.travel_invite_answer(
            travel_api.InviteAnswer(accept=False))
        check("invite: beg-off answers", r["accepted"] is False)
        check("invite: the slight is remembered (-8)",
              ie._rel_score(conn, guest[0], pid, "OPINION_OF") == op_b - 8)
        check("invite: their next turn is urgent",
              (ie._notes.get(guest[0]) or {}).get("urge", 0) >= 5)
        check("invite: the ask is cleared", nt.pending_invite() is None)

        # Accept (a fresh ask): the player's OWN dawn plan stands, aimed at
        # the guest's home — the standard muster machinery from here on.
        nt.set_invite({"leader": guest[0], "name": guest[1],
                       "home": guest[3], "home_name": "their keep",
                       "from_fort": fort, "asked_day": today,
                       "depart_day": today + 1, "line": "Ride with me."})
        r2 = travel_api.travel_invite_answer(
            travel_api.InviteAnswer(accept=True))
        check("invite: acceptance plans the shared dawn road",
              r2.get("accepted") is True)
        p_now = travel_api._load_pending()
        check("invite: the pending trip aims at their home",
              p_now is not None and p_now["row"]["to"] == guest[3])
        check("invite: it departs at first light",
              p_now is not None and p_now["depart_at"] > de.now_abs(conn))
        check("invite: the ask is consumed", nt.pending_invite() is None)
        travel_api._save_pending(None)

        # Silence: unanswered by their departure = a refusal, mildly taken.
        nt.set_invite({"leader": guest[0], "name": guest[1],
                       "home": guest[3], "home_name": "their keep",
                       "from_fort": fort, "asked_day": today,
                       "depart_day": today + 1, "line": "Ride with me."})
        op_c = ie._rel_score(conn, guest[0], pid, "OPINION_OF")
        events2 = []
        nt.daily_pass(today + 1, events2)
        check("invite: silence reads as refusal (-4)",
              ie._rel_score(conn, guest[0], pid, "OPINION_OF") == op_c - 4)
        check("invite: the stale ask is swept", nt.pending_invite() is None)

        # --- 9. NO SILENT FAILURES (live play: the mute page) -----------------
        # a) An interrupted hunt RESUMES instead of reporting a search that
        #    never ran.
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        # A CLEAN clock, forward of everything staged above: rewinding into
        # a stale arrival beat's window pins the page (live_overrides) and
        # the hunt can never step — that is the WAIT case, not this one.
        set_clock(conn, 1300)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = chain[2]
        ie._note_sighting(pg, T1["cid"], chain[2], now)
        ie._note_sighting(pg, pid, R0, now)
        rec9 = ee.start_fetch(conn, fort, pg, pg_name, pid, "the lord",
                              T1["cid"], T1["name"], locations, roster, pid,
                              [], now)
        s9 = (ie._notes.get(pg) or {}).get("search")
        check("durable: the hunt stands", bool(s9))
        ie._abort_search(conn, pg, pg_name, s9, now, "was stopped on the way")
        check("durable: the abort left its stamp",
              (ie._notes.get(pg) or {}).get("search_aborted_min") == now)
        pump_minutes(conn, ie, fort, locations, roster, pid, 1300, 2)
        # The resumed hunt may already have FOUND her within these pumps
        # (the instant step makes resumes fast) — assert the retry fired
        # and the errand did not conclude failure, not that the hunt is
        # still mid-walk.
        check("durable: the interrupted hunt resumed, not not_found",
              rec9.get("hunt_retries") == 1
              and rec9["outcome"] != "not_found")
        pump_minutes(conn, ie, fort, locations, roster, pid, 1302, 16)
        check("durable: the resumed hunt carried the errand through",
              rec9["stage"] == "done" and rec9["outcome"] == "accepted")

        # b) A lord's report is owed: a return that dies short of him is
        #    walked again — the OLD code marked it 'lost', silently ("he
        #    just slid into the room and stood in the corner").
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1330)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R1
        ie._note_sighting(pg, pid, R0, now)
        rec9b = ee._mint(conn, fort, "fetch", pg, pg_name, pid, "the lord",
                         T2["cid"], T2["name"], None, now)
        rec9b["stage"] = "return"
        rec9b["outcome"] = "not_found"
        events9 = pump_minutes(conn, ie, fort, locations, roster, pid, 1330,
                               10)
        check("durable: the report walked again instead of dying silent",
              rec9b.get("report_retries", 0) >= 1)
        check("durable: the report reached the lord",
              rec9b["stage"] == "done" and rec9b["outcome"] == "not_found")
        check("durable: the failure was SPOKEN",
              # bug inbox 10-21 eve: spoken lines are bubbles (npc_scene
              # talk queue), no longer Chronicle text
              any("could not find" in e for e in events9)
              or any("could not find" in str(l.get("text"))
                     for l in __import__("db.npc_scene", fromlist=["x"])
                     ._talk["lines"]))

        # c) The waiting page's feet belong to the errand: the summon-stage
        #    wait holds no search/follow note, yet neither the rota (valet
        #    shadow included) nor the league may move him — else the
        #    summoned soul's follow arms cold and dies.
        import random as _rnd
        import tick_engine
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1360)
        now = de.now_abs(conn)
        rec9c = ee._mint(conn, fort, "fetch", pg, pg_name, pid, "the lord",
                         T1["cid"], T1["name"], None, now)
        rec9c["stage"] = "summon"
        check("durable: a live errand marks its actor engaged",
              pg in ee.active_actor_cids())
        locations[pid] = R0
        locations[pg] = R1
        locations[T1["cid"]] = R1
        # The summoned soul deciding is spoken for too (audit: the rota
        # could move HER mid-decision — the mirror of the page bug).
        ie._note(T1["cid"])["summons"] = {"errand_id": rec9c["id"],
                                          "page_cid": pg}
        check("audit: a deciding soul is spoken for",
              T1["cid"] in ie.spoken_for_cids())
        tick_engine._castle_pass(fort, 10, "probe-day-wait", locations,
                                 set(), [], _rnd.Random(7))
        check("durable: the rota leaves the waiting page where he stands",
              locations.get(pg) == R1)
        check("audit: the rota leaves the deciding soul where she stands",
              locations.get(T1["cid"]) == R1)
        ie._note(T1["cid"]).pop("summons", None)
        rec9c["stage"] = "done"
        rec9c["done_min"] = now
        check("durable: a done errand frees the actor",
              pg not in ee.active_actor_cids())
        # The lord's NEWEST word wins: a stale standing order must not
        # obedience-brood a page right through a fresh fetch. (Target
        # placed TWO rooms off with no sighting — an instant-found here
        # would open a scene that bleeds into the next scenario.)
        from db import order_engine as oe9
        oe9.give_order(conn, pg, "goto", R1, "the courtyard", 240, now)
        ee._errands.clear()
        ie._notes.clear()
        locations[pg] = R0
        locations[T1["cid"]] = chain[2]
        ee.start_fetch(conn, fort, pg, pg_name, pid, "the lord",
                       T1["cid"], T1["name"], locations, roster, pid,
                       [], now)
        check("audit: a fresh errand supersedes the standing order",
              oe9.active_order(conn, pg, now) is None)
        ee._errands.clear()
        ie._notes.clear()

        # c2) THE LORD'S ERRAND OUTRANKS TWO SERVANTS' TALK. A live background
        #     scene owns the single-flight slot and used to return out of pump
        #     above the summons lane, so the summoned soul's DECISION never
        #     ran: the errand sat at 'summon' until it timed out as silence.
        #     The scene now YIELDS for a PLAYER summons (paused, never closed),
        #     and the answer lands even though the summoned soul is one of the
        #     two talkers — parley_session.busy_cids would otherwise have
        #     skipped her in the lane AND deferred her in _execute.
        from db import npc_scene as _ns9
        if _ns9.live():
            _ns9.close("probe reset")
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1200)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R1
        locations[T1["cid"]] = R1
        locations[N["cid"]] = R1
        rec9e = ee._mint(conn, fort, "fetch", pg, pg_name, pid, "the lord",
                         T1["cid"], T1["name"], None, now)
        rec9e["stage"] = "summon"
        rec9e["asked_min"] = now
        rec9e["asked_tick"] = ie._pulse_tick["n"]
        ie._note(T1["cid"])["summons"] = {
            "errand_id": rec9e["id"], "page_cid": pg, "page_name": pg_name,
            "principal_cid": pid, "principal_name": "the lord",
            "line": "My lord asks that you attend him.",
            "asked_min": now, "asked_tick": ie._pulse_tick["n"]}
        check("yield: the player's pending summons is named",
              T1["cid"] in ee.player_summons_pending(pid))
        opened9 = _ns9.open_scene(conn, fort,
                                  {"cid": T1["cid"], "name": T1["name"]},
                                  {"cid": N["cid"], "name": N["name"]},
                                  R1, now, opening="A word with you.",
                                  reason="probe", tone="talk")
        check("yield: a background talk is running", bool(opened9)
              and _ns9.live() is not None)
        events9e = []
        for _ in range(2):   # one forced decision per pump
            ie.pump(conn, fort, locations, roster, pid, events9e, None,
                    dispatch=True)
            if rec9e["stage"] != "summon":
                break
        check("yield: the summons was ANSWERED though a talk held the slot",
              rec9e["stage"] != "summon")
        check("yield: an accepted summons closes the talk she walks out of",
              (_ns9.live() is None) if rec9e.get("outcome") == "accepted"
              else (_ns9.live() is not None))
        if _ns9.live():
            _ns9.close("probe done")
        ie._notes.clear()
        ee._errands.clear()

        # d) The FIRST step is instant (the order visibly takes effect);
        #    the rest keeps game-time pacing (the player's design call).
        #    And the return leg is SEEDED: the page tries where he left
        #    his lord before any ask-around hunt.
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 1390)
        now = de.now_abs(conn)
        far = chain[2]
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = far
        ie._note_sighting(pg, T1["cid"], far, now)
        rec9d = ee.start_fetch(conn, fort, pg, pg_name, pid, "the lord",
                               T1["cid"], T1["name"], locations, roster,
                               pid, [], now)
        start_room = locations.get(pg)
        check("instant: the first step needs no tick", start_room != R0)
        check("instant: the pulse will tell the client to re-read",
              ie.pop_moved_flag() is True)
        check("return: the errand remembers where the lord stood",
              rec9d.get("principal_room") == R0)
        ee._start_return(conn, fort, rec9d, locations, roster, pid, [],
                         now, stage="return")
        sighting = ie._recall_sighting(pg, pid)
        check("return: the walk home tries where he left the lord",
              bool(sighting) and sighting[0] == R0)
        ee._errands.clear()
        ie._notes.clear()

        # --- bugs-1124 P5: FETCH INTO THE LORD'S PRIVATE CHAMBER -------------
        # The arrival is decided at arrival, by who is truly in the room; a
        # fetched soul passes a PRIVACY / NIGHT_BAR door of a room the lord
        # owns and is inside, never a thrown bolt; a return to an unmoved
        # lord asks no bystander.
        from db import door_locks as dl, door_state as dst
        from db import sneak_state
        ie._notes.clear()
        ee._errands.clear()
        _priv = None
        for _r in rows(conn, """
                MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                      -[:CONTAINS]->(r:LocationNode)
                WHERE r.type = 'Room' RETURN r.id ORDER BY r.id""", {"f": fort}):
            _row = dl._room_row(conn, _r[0])
            _bl = (_row or {}).get("blob") or {}
            _own = _bl.get("owner_cids") or []
            _adj = sneak_state._adjacent_rooms(conn, _r[0])
            if int(_bl.get("privacy") or 0) >= 3 and _own and _adj:
                _priv = (_r[0], _own[0], sorted(_adj)[0])
                break
        check("private chamber: the world has an owned privacy-3 room", bool(_priv))
        if _priv:
            S, O, DOOR = _priv
            guest = next(m["cid"] for m in roster
                         if m["cid"] not in (O, pg) and not m.get("is_player")
                         and m["cid"] != pid)
            locations.clear()
            locations[O] = S
            locations[guest] = DOOR
            day_min = (de.now_abs(conn) // 1440) * 1440
            for label, minute, want in (("by day", day_min + 600, dl.PRIVACY),
                                        ("by night", day_min + 1400, dl.NIGHT_BAR)):
                v = dl.door_verdict(conn, {"id": guest}, S, minute,
                                    locations=locations, from_room=DOOR)
                if v[3] != want:     # a servant/lover of the owner in this world
                    check(f"private chamber {label}: (world gives verdict {v[3]}; skipped)", True)
                    continue
                check(f"private chamber {label}: the guest alone is refused ({want})", not v[0])
                check(f"private chamber {label}: escorted by the lord's word she passes",
                      ie._escorted_passage(conn, guest, S, minute, locations, O))
                locations[O] = DOOR
                check(f"private chamber {label}: the lord not inside -> no escort",
                      not ie._escorted_passage(conn, guest, S, minute, locations, O))
                locations[O] = S
                dst.set_state(conn, S, DOOR, "bolted", O, S, minute)
                check(f"private chamber {label}: a thrown bolt still stops her",
                      not ie._escorted_passage(conn, guest, S, minute, locations, O))
                dst.clear(conn, S, DOOR)
            # the resolver: here / stopped at the door, never pre-baked
            ie._notes.clear()
            locations[pg] = S
            locations[guest] = S
            s_here = {"fetched_cid": guest, "fetched_name": "Joan", "opening": "stale", "why": None}
            ie._resolve_fetch_arrival(s_here, pg, locations)
            # PLAN_opener (11-30): no canned 'as you bade' - the page says it in his own first turn
            check("arrival: all together -> no line written, the fact stated as his why",
                  s_here["opening"] is None and "Joan" in (s_here["why"] or ""))
            locations[guest] = DOOR
            s_out = {"fetched_cid": guest, "fetched_name": "Joan", "opening": "stale", "why": None}
            ie._resolve_fetch_arrival(s_out, pg, locations)
            check("arrival: fetched left at the door -> no 'as you bade', the fact stated",
                  s_out["opening"] is None and "stopped" in (s_out["why"] or ""))
            # an unmoved lord: the return walk asks no bystander
            locations.clear()
            locations[pid] = R0
            locations[pg] = R1
            recd = {"actor": pg, "actor_name": pg_name, "principal": pid,
                    "principal_name": "the lord", "principal_room": R0,
                    "target": guest, "target_name": "Joan", "created_min": 0,
                    "stage": "lead", "outcome": "accepted", "kind": "fetch"}
            ee._start_return(conn, fort, recd, locations, roster, pid, [],
                             de.now_abs(conn), stage="lead")
            _sr = (ie._notes.get(pg) or {}).get("search") or {}
            check("return: an unmoved lord -> straight back (direct_room), fetched named",
                  _sr.get("direct_room") == R0 and _sr.get("fetched_cid") == guest)

            # R-P5 (bugs-1124): the fetched soul a STEP BEHIND at arrival is brought in
            # on her follow, never cut loose and called 'strayed'.
            ee._errands.clear()
            ie._notes.clear()
            locations.clear()
            locations[pid] = R0
            locations[pg] = R0
            locations[guest] = R1
            ie._note(guest)["follow"] = {"t_cid": pg, "t_name": pg_name,
                                         "is_player": False, "reason": "summons",
                                         "stalls": 0}
            recb = dict(recd, id="r5_behind", fort=fort, outcome="accepted",
                        stage="lead", created_min=de.now_abs(conn),
                        target=guest)
            ee._step_report(conn, fort, recb, locations, roster, {}, pid, [],
                            de.now_abs(conn))
            check("R-P5: a target a step behind keeps her follow, errand not strayed/done",
                  bool((ie._notes.get(guest) or {}).get("follow"))
                  and recb["outcome"] == "accepted"
                  and recb["stage"] == ee.AWAITING_TARGET)
            ee._errands[recb["id"]] = recb
            check("AFK-1129: the page at the lord is free while she lags (not page_engaged, "
                  "not errand-bound), her feet still the errand's",
                  not ee.page_engaged(pg) and pg not in ee.active_actor_cids()
                  and guest in ee.fetch_target_cids()
                  and ee.principal_of_fetched(guest) == pid)
            locations[guest] = R0
            ee._step_report(conn, fort, recb, locations, roster, {}, pid, [],
                            de.now_abs(conn))
            check("R-P5: once she is in, the follow is released and the errand done",
                  not (ie._notes.get(guest) or {}).get("follow")
                  and recb["outcome"] == "accepted" and recb["stage"] == "done")

            # R3-P5 (bugs-1124): the page reached the lord a step ahead and the parley opened with
            # {lord, page}; the fetched soul who steps in later is ADMITTED to that talk, and if
            # the page leaves first her tail names the LORD, so she still reaches him (no relaunch).
            class _TalkMain:
                pass
            _tm = _TalkMain()
            _tm.admitted = []
            _tm._admit_to_parley = lambda cid, why=None: (
                _tm.admitted.append((cid, why)), _tm.active_parley_members.add(cid))
            _orig_ml = ie._main_live
            ie._main_live = lambda: _tm
            try:
                ee._errands.clear()
                ie._notes.clear()
                locations.clear()
                locations[pid] = R0
                locations[pg] = R0
                locations[guest] = R1
                _tm.character_locations = locations
                _tm.active_parley_members = {pid, pg}
                ie._note(guest)["follow"] = {"t_cid": pg, "t_name": pg_name,
                                             "is_player": False, "reason": "summons",
                                             "stalls": 0}
                recl = dict(recd, id="r3p5_late", fort=fort, outcome="accepted",
                            stage="lead", created_min=de.now_abs(conn), target=guest)
                ee._errands[recl["id"]] = recl
                check("R3-P5: the live fetch's principal is named for her passage",
                      ee.principal_of_fetched(guest) == pid
                      and ie._fetch_principal(guest) == pid)
                ee._step_report(conn, fort, recl, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                check("R3-P5: page at the lord -> her tail now names the LORD",
                      ((ie._notes.get(guest) or {}).get("follow") or {}).get("t_cid") == pid
                      and recl.get("page_arrived") is True and not _tm.admitted)
                locations[pg] = R1          # the page leaves (talk dismissed him)
                _tm.active_parley_members = {pid}   # ...and is no longer in the talk
                ee._step_report(conn, fort, recl, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                check("R3-P5: the page gone, no relaunched search and the errand still waits for her",
                      not (ie._notes.get(pg) or {}).get("search")
                      and recl["stage"] == ee.AWAITING_TARGET
                      and ((ie._notes.get(guest) or {}).get("follow") or {}).get("t_cid") == pid)
                locations[guest] = R0       # she reaches the lord
                ee._step_report(conn, fort, recl, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                check("R3-P5: she reaches the lord though the page left -> errand done, accepted",
                      recl["stage"] == "done" and recl["outcome"] == "accepted"
                      and not (ie._notes.get(guest) or {}).get("follow"))
                check("R3-P5: the page left the talk, so she is not drawn into it",
                      not _tm.admitted)
                # afk-1129 rev1: the FREED page left, but the lord still talks with
                # another soul -> she is admitted on stepping in, her join queued once
                ee._errands.clear()
                ie._notes.clear()
                ee.pop_late_joins()
                locations.clear()
                locations[pid] = R0
                locations[pg] = R0
                locations[guest] = R1
                _tm.active_parley_members = {pid, pg}
                _tm.admitted.clear()
                ie._note(guest)["follow"] = {"t_cid": pg, "t_name": pg_name,
                                             "is_player": False, "reason": "summons",
                                             "stalls": 0}
                recf = dict(recd, id="rev1_freed", fort=fort, outcome="accepted",
                            stage="lead", created_min=de.now_abs(conn), target=guest)
                ee._errands[recf["id"]] = recf
                ee._step_report(conn, fort, recf, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                # the freed page takes a NEW fetch: the errand state shows that one
                recg = dict(recd, id="rev1_next", fort=fort, outcome=None,
                            stage="hunt", created_min=de.now_abs(conn), target="probe_b")
                ee._errands[recg["id"]] = recg
                check("rev1: a live errand is shown before one only awaiting its target",
                      recf["stage"] == ee.AWAITING_TARGET
                      and ee.active_errand_of(pid) is recg)
                ee._errands.pop(recg["id"], None)
                locations[pg] = R1
                _tm.active_parley_members = {pid, "probe_other"}
                locations[guest] = R0
                ee._step_report(conn, fort, recf, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                _lj = ee.pop_late_joins()
                check("rev1: the freed page gone, the lord still talking -> she is admitted",
                      _tm.admitted == [(guest, ee.FETCHED_ADMIT_WHY)]
                      and [e.get("cid") for e in _lj] == [guest]
                      and not ee.pop_late_joins())
                # ...and the usual late step-in, page still in the talk: admitted, with the why
                ee._errands.clear()
                ie._notes.clear()
                locations.clear()
                locations[pid] = R0
                locations[pg] = R0
                locations[guest] = R1
                _tm.active_parley_members = {pid, pg}
                _tm.admitted.clear()
                ie._note(guest)["follow"] = {"t_cid": pg, "t_name": pg_name,
                                             "is_player": False, "reason": "summons",
                                             "stalls": 0}
                recn = dict(recd, id="r3p5_step", fort=fort, outcome="accepted",
                            stage="lead", created_min=de.now_abs(conn), target=guest)
                ee._step_report(conn, fort, recn, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                locations[guest] = R0
                ee._step_report(conn, fort, recn, locations, roster, {}, pid, [],
                                de.now_abs(conn))
                check("R3-P5: the late step-in is admitted to the open talk with the 'sent for' why",
                      _tm.admitted == [(guest, ee.FETCHED_ADMIT_WHY)]
                      and guest in _tm.active_parley_members and recn["stage"] == "done")
            finally:
                ie._main_live = _orig_ml
        ee._errands.clear()
        ie._notes.clear()

        # --- bf1107 D-SERV-4: WHO THE FETCH PICKER MAY OFFER ----------------
        # "Fetch shows people who are not present in the castle": the pickers
        # filter the circles by /api/player/fort_present, which must be the
        # very roster a fetch is validated against (errand_engine).
        fp = player_api.player_fort_present()
        fort_ids = {m["cid"] for m in de._load_roster(conn, fort)} - {pid}
        check("fort_present: names the lord's fort", fp.get("fort") == fort)
        check("fort_present: the ids are errand_engine's fort roster, lord excluded",
              set(fp.get("ids") or []) == fort_ids)
        check("fort_present: a fetchable resident is offered",
              T1["cid"] in (fp.get("ids") or []))
        _outsider = rows(conn, "MATCH (c:Character) WHERE NOT c.id IN $ids "
                               "AND c.id <> $pid RETURN c.id LIMIT 1",
                         {"ids": sorted(fort_ids), "pid": pid})
        check("fort_present: a soul off the roster is not offered",
              bool(_outsider) and _outsider[0][0] not in (fp.get("ids") or []))
    finally:
        close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
