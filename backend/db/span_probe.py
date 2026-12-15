"""
span_probe.py — headless probe for The Span engine (plans/the-span.md, Phase 1).

Verifies on isolated world copies:
  (a) 7-day span with empty slots vs 7 plain /api/tick-equivalent day-ticks:
      war, lifecycle, off-screen and finance state outside the household match
      (prints any difference with its key).
  (b) The same 7-day span replayed on a second copy is byte-identical.
  (c) A peace offer forced to arrive on day 3 makes step 3 return a wake.
  (d) begin is refused during an open parley (plus player-eye cases: begin
      twice refused, reload mid-span returns open_span from intent, stop on
      day 1, imprisoned lord allowed with prisoner=True, wake on last day).
  (e) After a 14-day span no league soul and not the lord lost health to hunger
      or exhaustion, and their bars lie in the dealt ranges for the landing hour.
  (f) Per-day wall time printed.

Run through the probe runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _household_cids(conn, pid, fort_id):
    """Set of cids belonging to the player's household/fortification."""
    cids = {pid} if pid else set()
    if not fort_id:
        return cids
    nodes = {fort_id}
    for r in _rows(conn,
                   "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                   "RETURN s.id ORDER BY s.id", {"f": fort_id}):
        nodes.add(r[0])
    for r in _rows(conn,
                   "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
                   "-[:CONTAINS]->(rm:LocationNode) "
                   "RETURN rm.id ORDER BY rm.id", {"f": fort_id}):
        nodes.add(r[0])
    node_list = sorted(nodes)
    for r in _rows(conn,
                   "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                   "WHERE l.id IN $ids RETURN c.id ORDER BY c.id",
                   {"ids": node_list}):
        cids.add(r[0])
    for r in _rows(conn,
                   "MATCH (c:Character) WHERE c.home_id IN $ids "
                   "RETURN c.id ORDER BY c.id",
                   {"ids": node_list}):
        cids.add(r[0])
    return cids


_LORD = {"pid": None}   # set in main_ once the lord is known


def _outside_household_snapshot(conn, household_cids, fort_id):
    """Snapshot of war, lifecycle, off-screen and finance state outside the
    player's household."""
    snap = {}
    gs = _one(conn,
              "MATCH (g:GameState) RETURN "
              "g.current_date, g.current_time, "
              "coalesce(g.war_state, ''), "
              "coalesce(g.lifecycle_state, ''), "
              "coalesce(g.off_screen_state, ''), "
              "coalesce(g.finance_state, '')")
    if gs:
        d = gs[0].isoformat() if hasattr(gs[0], "isoformat") else str(gs[0])
        snap["clock"] = f"{d}@{int(gs[1] or 0)}"
        for idx, key in ((2, "war.game_state"),
                         (3, "lifecycle.game_state"),
                         (4, "off_screen.game_state"),
                         (5, "finance.game_state")):
            raw = gs[idx] or ""
            try:
                snap[key] = json.loads(raw) if raw else {}
            except Exception:
                snap[key] = raw
        # The lord's OWN spymaster's docket card (spy_staff._tick_suggestions) names a soul of
        # his seat's household, so it is household state: the span's home deed roll (plans/
        # the-span.md §4) may kill or wound one of them where plain waiting leaves the seat to
        # the idle engine, and the spymaster then names another (2026-11-10: a jester slain on
        # day 3 of the span). Every other lord's suggestions stay compared.
        _fin = snap.get("finance.game_state")
        if isinstance(_fin, dict):
            if isinstance(_fin.get("spy_suggestions"), dict) and _LORD["pid"]:
                _fin["spy_suggestions"] = {k: v for k, v in _fin["spy_suggestions"].items()
                                           if k != _LORD["pid"]}
            # Player-household walk-up UI keys written by finance_elbow.pass_ on live hourly
            # ticks (intentionally skipped during a Span per span_engine.py — 2026-12-07).
            for _ek in ("elbow_done", "elbow_intro_seen"):
                _fin.pop(_ek, None)

    # War tables & edges
    snap["war.nodes"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (w:WarNode) RETURN w.id, w.cb, w.attacker_title, "
            "w.defender_title, w.goal_title, w.started_day, w.ended_day, "
            "w.status, w.outcome, w.score, w.detail ORDER BY w.id")
    ]
    snap["war.hosts"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (h:HostNode) RETURN h.id, h.war_id, h.owner_title, h.side, "
            "h.commander_cid, h.loc_id, h.target_loc, h.banners, h.state "
            "ORDER BY h.id")
    ]
    snap["war.truces"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (a:TitleNode)-[r:TRUCE_WITH]->(b:TitleNode) "
            "RETURN a.id, b.id, r.until_day ORDER BY a.id, b.id")
    ]
    snap["war.occupied"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (a:TitleNode)-[r:OCCUPIED_BY]->(b:TitleNode) "
            "RETURN a.id, b.id, r.war_id, r.since_day ORDER BY a.id, b.id")
    ]
    snap["war.claims"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (c:Character)-[r:CLAIM_ON]->(t:TitleNode) "
            "RETURN c.id, t.id, r.kind, r.since_day, r.expires_day "
            "ORDER BY c.id, t.id, r.kind")
    ]

    # Lifecycle state outside the household
    outside_life = []
    for r in _rows(
            conn,
            "MATCH (c:Character) RETURN c.id, coalesce(c.is_dead, false), "
            "coalesce(c.death_cause, ''), c.died_on, coalesce(c.died_minute, 0), "
            "coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), "
            "c.pregnant_due, coalesce(c.pregnant_by, '') "
            "ORDER BY c.id"):
        if r[0] not in household_cids:
            outside_life.append(list(r))
    snap["lifecycle.outside_chars"] = outside_life

    # Off-screen overnight deeds outside the household fort
    # Outside the household: the lord's own settlement is the span's home roll
    # (plans/the-span.md §4), which plain waiting leaves to the idle engine.
    _lp = ""
    try:
        from db import word as _word
        _lp = _word.lord_place(conn, _LORD["pid"]) or "" if _LORD["pid"] else ""
    except Exception as _exc:
        print(f"[span_probe] lord_place skipped: {_exc}")
    snap["off_screen.deeds"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (d:Deed) WHERE d.origin = 'overnight' AND d.place_id <> $lp "
            "RETURN d.id, d.kind, d.victim_id, d.place_id, d.county_id, d.minute "
            "ORDER BY d.id", {"lp": _lp})
    ]

    # Finance state outside the household: TitleNode treasuries/strengths, LedgerNodes, outside larders
    hh_titles = {
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE c.id IN $cids RETURN t.id ORDER BY t.id",
            {"cids": sorted(household_cids)},
        )
    }
    snap["finance.titles"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0), "
            "coalesce(t.military_strength, 0) ORDER BY t.id")
        if r[0] not in hh_titles
    ]
    snap["finance.ledgers"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (l:LedgerNode) RETURN l.id, l.title_id, l.day, l.kind, "
            "l.net, l.lines ORDER BY l.id")
        if r[1] not in hh_titles
    ]
    snap["finance.larders"] = [
        list(r) for r in _rows(
            conn,
            "MATCH (l:LocationNode {type: 'Fortification'}) "
            "WHERE l.id <> $f RETURN l.id, coalesce(l.larder, -1) ORDER BY l.id",
            {"f": fort_id or ""})
    ]
    return snap


def _diff_snapshots(snap_a, snap_b):
    """Return list of (key, val_a, val_b) for any differing key."""
    diffs = []
    all_keys = sorted(set(snap_a.keys()) | set(snap_b.keys()))
    for k in all_keys:
        va = snap_a.get(k)
        vb = snap_b.get(k)
        ja = json.dumps(va, sort_keys=True, default=str)
        jb = json.dumps(vb, sort_keys=True, default=str)
        if ja != jb:
            diffs.append((k, ja[:240], jb[:240]))
    return diffs


def _prepare_calm_start(conn, pid):
    """Ensure the player starts at home, not on a road journey or in parley."""
    conn.execute(
        "MATCH (g:GameState) SET g.current_mode = 'solitary', g.journeys = '[]', "
        "g.pending_trip = ''"
    )
    try:
        import parley_session
        parley_session.clear_all()
    except Exception:
        pass
    try:
        from db import sneak_state
        sneak_state.clear_sneaking(conn, pid, reason="span")
    except Exception:
        pass


def main_():
    import main as m
    import tick_engine
    import span_api
    from db import span_engine, needs, diplomacy as dp

    world_dir = os.environ["SOVEREIGN_WORLD_DIR"]
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="span_probe_")
    master_dir = os.path.join(work_root, "span_master_copy")
    os.makedirs(master_dir, exist_ok=True)
    master_db = os.path.join(master_dir, "world.kuzu")
    live_db = os.path.join(world_dir, "world.kuzu")

    pid = span_engine.player_id(m.conn)
    _LORD["pid"] = pid
    _prepare_calm_start(m.conn, pid)
    span_engine.ensure_schema(m.conn)
    fort_id = span_engine._player_fort(m.conn, pid)
    household_cids = _household_cids(m.conn, pid, fort_id)
    initial_locations = dict(m.character_locations)

    # Close and snapshot the clean booted world into master_db so every test
    # section starts from the exact same database bytes.
    m.conn.close()
    m.db.close()
    if os.path.exists(master_db + ".wal"):
        os.remove(master_db + ".wal")
    shutil.copyfile(live_db, master_db)
    if os.path.exists(live_db + ".wal"):
        shutil.copyfile(live_db + ".wal", master_db + ".wal")

    def reset_copy(label):
        try:
            m.conn.close()
        except Exception:
            pass
        try:
            m.db.close()
        except Exception:
            pass
        # Kuzu Law 11: remove old WAL BEFORE replacing world.kuzu.
        if os.path.exists(live_db + ".wal"):
            os.remove(live_db + ".wal")
        shutil.copyfile(master_db, live_db)
        if os.path.exists(master_db + ".wal"):
            shutil.copyfile(master_db + ".wal", live_db + ".wal")
        m.character_locations.clear()
        m.character_locations.update(initial_locations)
        m.active_parley_members.clear()
        new_db = kuzu.Database(live_db)
        new_conn = kuzu.Connection(new_db)
        m._rebind_conn(new_db, new_conn)
        span_engine._bind_conn(new_conn, force_reset=True)
        print(f"[span_probe] opened fresh world copy: {label}", flush=True)
        return new_conn

    # =========================================================================
    # (a) 7-day span with empty slots vs 7 plain /api/tick-equivalent day-ticks
    # =========================================================================
    conn_tick = reset_copy("copy_tick_7d")
    # bf1107 G-SPAN-3 (user 11-06): a span's LAST step lands at SPAN_LANDING_MIN (08:00) of
    # its last day, not at the start's clock time. The plain-tick arm waits the same
    # stretch (six whole days, then up to 08:00), so both copies stand at the same minute.
    _d_tick0, _t_tick0 = span_engine._clock(conn_tick)
    _last_tick = 1440 - int(_t_tick0) + int(span_engine.SPAN_LANDING_MIN)
    for day_i in range(7):
        tick_engine.post_tick(tick_engine.TickRequest(
            minutes=(1440 if day_i < 6 else _last_tick), skip_idle=True))
    snap_tick = _outside_household_snapshot(conn_tick, household_cids, fort_id)

    conn_span1 = reset_copy("copy_span_7d_1")
    all_wakes_off = {k: False for k in span_engine.DEFAULT_WAKES}
    beg1 = span_engine.begin(conn_span1, pid, 7, [], all_wakes_off)
    check("a.1 7-day span begin ok", bool(beg1.get("ok")), str(beg1))

    step_records_1 = []
    step_wall_times_7d = []
    for day_i in range(7):
        t0 = time.perf_counter()
        sr = span_engine.step(conn_span1, pid)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        step_wall_times_7d.append(dt_ms)
        step_records_1.append(sr)
        if sr.get("wake") and not sr.get("done"):
            span_engine.carry_on(conn_span1, pid)

    check("a.2 7-day span finished on step 7",
          bool(step_records_1[-1].get("done")) and not span_engine.is_open(conn_span1),
          str(step_records_1[-1]))

    snap_span1 = _outside_household_snapshot(conn_span1, household_cids, fort_id)
    raw_state_1 = _one(conn_span1, "MATCH (g:GameState) RETURN g.span_state")[0]
    diffs = _diff_snapshots(snap_tick, snap_span1)
    if diffs:
        for k, va, vb in diffs:
            print(f"[span_probe] DIFF key={k}:\n  tick={va}\n  span={vb}", flush=True)
    check("a.3 7-day span matches 7 plain day-ticks outside household",
          len(diffs) == 0,
          f"differing keys: {[d[0] for d in diffs]}")

    # =========================================================================
    # (b) The same span replayed on a second copy is byte-identical
    # =========================================================================
    conn_span2 = reset_copy("copy_span_7d_2")
    beg2 = span_engine.begin(conn_span2, pid, 7, [], all_wakes_off)
    step_records_2 = []
    for day_i in range(7):
        sr = span_engine.step(conn_span2, pid)
        step_records_2.append(sr)
        if sr.get("wake") and not sr.get("done"):
            span_engine.carry_on(conn_span2, pid)

    snap_span2 = _outside_household_snapshot(conn_span2, household_cids, fort_id)
    raw_state_2 = _one(conn_span2, "MATCH (g:GameState) RETURN g.span_state")[0]
    j_steps_1 = json.dumps(step_records_1, sort_keys=True, default=str)
    j_steps_2 = json.dumps(step_records_2, sort_keys=True, default=str)
    j_snap_1 = json.dumps(snap_span1, sort_keys=True, default=str)
    j_snap_2 = json.dumps(snap_span2, sort_keys=True, default=str)
    check("b.1 replayed 7-day span step outputs are byte-identical",
          j_steps_1 == j_steps_2)
    _b2_diffs = _diff_snapshots(snap_span1, snap_span2)
    _b2_keys = [d[0] for d in _b2_diffs]
    for _k, _va, _vb in _b2_diffs:
        print(f"  b.2 {_k}\n    run1={json.dumps(_va, default=str)[:600]}\n"
              f"    run2={json.dumps(_vb, default=str)[:600]}")
    _st1 = json.loads(raw_state_1 or "{}")
    _st2 = json.loads(raw_state_2 or "{}")
    _b2_state = sorted(k for k in set(_st1) | set(_st2) if _st1.get(k) != _st2.get(k))
    check("b.2 replayed 7-day span world snapshot and span_state are byte-identical",
          j_snap_1 == j_snap_2 and raw_state_1 == raw_state_2 and bool(raw_state_1),
          f"snapshot keys differing: {_b2_keys}; span_state keys differing: {_b2_state}")

    # =========================================================================
    # (c) A peace offer forced to arrive on day 3 makes step 3 return a wake
    # =========================================================================
    conn_wake = reset_copy("copy_peace_wake")
    d0, t0_min = span_engine._clock(conn_wake)
    start_day = d0.toordinal()
    my_top, _held = span_engine._lord_title_ids(conn_wake, pid)
    other_row = _one(
        conn_wake,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "AND t.id <> $mt RETURN c.id, t.id ORDER BY t.id",
        {"p": pid, "mt": my_top or ""},
    )
    enemy_cid, enemy_tid = (other_row[0], other_row[1]) if other_row else ("", "")
    war_id = "war_span_probe_peace"
    # Kuzu Law 10: every STRING column on WarNode is written non-null.
    conn_wake.execute(
        "CREATE (w:WarNode {id: $id, cb: 'cb_border_raid', "
        "attacker_title: $atk, defender_title: $def, goal_title: $def, "
        "claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', "
        "outcome: '', score: -50, tier: 'A', holy: false, detail: $det, "
        "private: false})",
        {
            "id": war_id,
            "atk": enemy_tid,
            "def": my_top or enemy_tid,
            "d": int(start_day),
            "det": json.dumps({"atk_name": "Enemy Realm", "def_name": "Your Realm",
                               "cb_name": "a border raid"}),
        },
    )
    sent_inst = dp.send(
        conn_wake,
        "peace_offer",
        enemy_cid,
        pid,
        {
            "war_id": war_id,
            "sender_side": "attacker",
            "winner_side": "defender",
            "basket": ["gold:10"],
            "mode": "terms",
            "ask": True,
            "cover": "",
        },
        start_day,
        from_title=enemy_tid,
        to_title=my_top or "",
    )
    inst_id = sent_inst["id"]
    dst = dp.load_state(conn_wake)
    dst["cursor"] = int(start_day)
    dst["instruments"][inst_id]["arrive_day"] = int(start_day + 3)
    dp.save_state(conn_wake, dst)

    intent_pre = span_api.span_intent()
    # NO OMNISCIENCE (bf1104d, report 20261104-213443): an instrument riding TO
    # the lord is not in his hands - the ledger lists only his own
    check("c.1 an instrument riding TO the lord is not in his while-away ledger",
          not any(i.get("id") == inst_id
                  for i in (intent_pre.get("instruments") or [])),
          str(intent_pre.get("instruments")))

    wakes_letter_only = {k: (k == "letter") for k in span_engine.DEFAULT_WAKES}
    beg_c = span_api.span_begin(
        span_api.SpanBeginBody(days=7, slots=[], wakes=wakes_letter_only))
    check("c.2 begin ok for peace-offer wake test", bool(beg_c.get("ok")), str(beg_c))

    # Mail already in the post to the lord when the span begins (the 1st's monthly accounts)
    # or routine letters dispatched on day 1 (e.g. Living Towns P3 render_day.digest_pass
    # evening digest when pid is absent from headless character_locations — 2026-12-07):
    # ordinary 'letter' wakes (never peace_offer and never inst_id) are allowed on steps 1-2.
    from db import post_engine as _pe_c
    _mail_before_c = {l.get("id") for l in _pe_c.all_letters(conn_wake)
                      if l.get("recipient_cid") == pid}

    def _c3_quiet(w):
        return w is None or (
            w.get("kind") == "letter"
            and w.get("ref") != inst_id
            and (w.get("ref") in _mail_before_c
                 or _pe_c.load_letter(conn_wake, w.get("ref") or "") is not None)
        )

    s1 = span_api.span_step()
    s2 = span_api.span_step()
    s3 = span_api.span_step()
    check("c.3 steps 1 and 2 have no wake (but for mail already in the post before the span)",
          _c3_quiet(s1.get("wake")) and _c3_quiet(s2.get("wake")),
          f"s1={s1.get('wake')}, s2={s2.get('wake')}, mail_before={sorted(_mail_before_c)}")
    check("c.4 step 3 returns peace_offer wake for arrived instrument",
          isinstance(s3.get("wake"), dict)
          and s3["wake"].get("ref") == inst_id
          and s3["wake"].get("kind") == "peace_offer"
          and s3["wake"].get("may_carry_on") is True,
          str(s3.get("wake")))

    # Reload mid-span: intent must return open_span with done == 3.
    intent_mid = span_api.span_intent()
    check("c.5 intent returns open_span mid-span (client reload safe)",
          isinstance(intent_mid.get("open_span"), dict)
          and intent_mid["open_span"].get("done") == 3)

    # Carry on and stop.
    co = span_api.span_carry_on()
    check("c.6 carry_on clears declinable wake",
          bool(co.get("ok")) and co["span"].get("wake") is None, str(co))
    st_res = span_api.span_stop()
    check("c.7 stop closes span at current day",
          bool(st_res.get("ok")) and bool(st_res.get("done"))
          and st_res["span"].get("status") == "closed", str(st_res))
    chron = span_api.span_chronicle(st_res["span"]["id"])
    check("c.8 chronicle endpoint returns closed span summary",
          bool(chron.get("ok"))
          and chron["chronicle"].get("days_done") == 3, str(chron))

    # =========================================================================
    # (d) Refusal during open parley + player-eye edge cases
    # =========================================================================
    conn_guard = reset_copy("copy_guards")
    conn_guard.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    beg_parley = span_engine.begin(conn_guard, pid, 3, [])
    check("d.1 begin refused during open parley",
          not beg_parley.get("ok") and "parley" in str(beg_parley.get("reason") or ""),
          str(beg_parley))
    conn_guard.execute("MATCH (g:GameState) SET g.current_mode = 'solitary'")

    # Begin twice refused; stop on day 1 works; imprisoned lord allowed.
    # Held the way the dungeon holds a soul: a PRISONER_OF edge to a title
    # that is not his own (dungeon.held reads exactly this).
    captor_row = _one(
        conn_guard,
        "MATCH (t:TitleNode) WHERE NOT EXISTS { MATCH (:Character {id: $p})"
        "-[:HOLDS_TITLE]->(t) } RETURN t.id ORDER BY t.id",
        {"p": pid},
    )
    if captor_row:
        _dg, _tg = span_engine._clock(conn_guard)
        conn_guard.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)",
            {"c": pid, "t": captor_row[0], "d": _dg.toordinal()})
    beg_pris = span_engine.begin(conn_guard, pid, 3, [])
    check("d.2 imprisoned lord is allowed to open a span with prisoner=True",
          bool(captor_row) and bool(beg_pris.get("ok"))
          and beg_pris["span"].get("prisoner") is True,
          str(beg_pris))
    if captor_row:
        conn_guard.execute(
            "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p",
            {"c": pid})
    beg_twice = span_engine.begin(conn_guard, pid, 3, [])
    check("d.3 beginning a second span while one is open is refused",
          not beg_twice.get("ok") and "already open" in str(beg_twice.get("reason") or ""),
          str(beg_twice))
    m.character_locations.update(initial_locations)
    s_day1 = span_engine.step(conn_guard, pid)
    # A council / moot / appointment wake (WP-C) may stop the clock on today
    # before any day is stepped: carry on to the day's own step.
    for _i in range(3):
        if (s_day1.get("wake") or {}).get("kind") not in ("council", "moot", "appointment"):
            break
        span_engine.carry_on(conn_guard, pid)
        s_day1 = span_engine.step(conn_guard, pid)
    stop_day1 = span_engine.stop(conn_guard, pid)
    check("d.4 stopping on day 1 closes cleanly with days_done=1",
          bool(s_day1.get("ok")) and bool(stop_day1.get("ok"))
          and stop_day1["span"].get("done") == 1)

    # Letter arriving on the last day of a 1-day span both reports the wake and
    # closes the span cleanly.
    from db import post_engine as pe
    beg_last = span_engine.begin(conn_guard, pid, 1, [], wakes_letter_only)
    _lid = pe.create_letter(conn_guard, enemy_cid or pid, pid,
                            "A word at the close.", intent="news")
    _ltr = pe.load_letter(conn_guard, _lid) if _lid else None
    if _ltr:
        pe.set_state(conn_guard, _ltr, "delivered_hand")
    s_last = span_engine.step(conn_guard, pid)
    check("d.5 letter arriving on the last day returns wake and closes span",
          bool(s_last.get("done")) and isinstance(s_last.get("wake"), dict)
          and s_last["wake"].get("kind") == "letter"
          and not span_engine.is_open(conn_guard),
          str(s_last))

    # =========================================================================
    # (e) 14-day span: no league soul and not the lord lost health to hunger or
    #     exhaustion, and their bars lie in the dealt ranges
    # =========================================================================
    conn_14 = reset_copy("copy_span_14d")
    d14, t14 = span_engine._clock(conn_14)
    start_min_14 = d14.toordinal() * 1440 + int(t14)
    league_cids = span_engine._league_cids(conn_14, pid, start_min_14)
    watched_cids = list(dict.fromkeys([pid] + league_cids))

    # Activate and deliberately stress hunger/energy/starving_days before the
    # 14-day span so that without SPAN_SUSPEND they would lose health.
    needs.activate_player(conn_14, pid, start_min_14)
    for cid in league_cids:
        needs.activate(conn_14, cid, start_min_14)
    for cid in watched_cids:
        conn_14.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.need_hunger = 0, c.need_hunger_at = $t, "
            "c.need_energy = 0, c.need_energy_at = $t, "
            "c.sick_until_day = 0, c.sick_fate = ''",
            {"id": cid, "t": int(start_min_14)},
        )

    health_before = {
        r[0]: int(r[1] if r[1] is not None else 60)
        for r in _rows(
            conn_14,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.health, 60) ORDER BY c.id",
            {"ids": watched_cids},
        )
    }

    beg_14 = span_engine.begin(conn_14, pid, 14, [], all_wakes_off)
    check("e.1 14-day span begin ok", bool(beg_14.get("ok")), str(beg_14))

    step_wall_times_14d = []
    last_14 = None
    for day_i in range(14):
        t0 = time.perf_counter()
        last_14 = span_engine.step(conn_14, pid)
        step_wall_times_14d.append((time.perf_counter() - t0) * 1000.0)
        if last_14.get("wake") and not last_14.get("done"):
            span_engine.carry_on(conn_14, pid)

    check("e.2 14-day span completed all 14 days",
          bool(last_14 and last_14.get("done"))
          and int(last_14["span"].get("done") or 0) == 14,
          str(last_14))

    # Check health: no watched soul lost health to hunger or exhaustion
    # (exclude anyone who caught a lifecycle illness during the 14 days).
    health_losses = []
    for r in _rows(
            conn_14,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.health, 60), coalesce(c.sick_until_day, 0), "
            "coalesce(c.death_cause, '') ORDER BY c.id",
            {"ids": watched_cids}):
        cid, h_after, sick_until, cod = r[0], int(r[1] or 0), int(r[2] or 0), str(r[3] or "")
        h_bef = health_before.get(cid, 60)
        if cod in ("starvation", "exhaustion"):
            health_losses.append((cid, h_bef, h_after, cod))
        elif sick_until == 0 and not cod and h_after < h_bef:
            health_losses.append((cid, h_bef, h_after, "health_drop"))

    check("e.3 no league soul and not the lord lost health to hunger/exhaustion",
          len(health_losses) == 0,
          f"losses={health_losses}")

    # Check dealt bar ranges at landing_min
    end_d, end_t = span_engine._clock(conn_14)
    landing_min = end_d.toordinal() * 1440 + int(end_t)
    hour = (landing_min // 60) % 24
    pre_meal = tuple((mh - 1) % 24 for mh in needs.MEAL_HOURS)
    post_meal = tuple(mh for mh in needs.MEAL_HOURS) + tuple(
        (mh + 1) % 24 for mh in needs.MEAL_HOURS)
    if hour in pre_meal:
        h_lo, h_hi = 58, 72
    elif hour in post_meal:
        h_lo, h_hi = 88, 98
    elif 6 <= hour < 10:
        h_lo, h_hi = 80, 92
    else:
        h_lo, h_hi = 74, 86

    if 6 <= hour <= 10:
        e_lo, e_hi = 85, 96
    elif 11 <= hour <= 17:
        e_lo, e_hi = 72, 86
    elif 18 <= hour <= 20:
        e_lo, e_hi = 62, 76
    else:
        e_lo, e_hi = 50, 64

    end_league = span_engine._league_cids(conn_14, pid, landing_min)
    dealt_check_cids = list(dict.fromkeys([pid] + end_league))
    out_of_range = []
    for cid in dealt_check_cids:
        lv = needs.read(conn_14, cid, landing_min)
        if not lv:
            continue  # no live bars: deal_bars rightly leaves this soul alone
        # Milestone 1 (2026-12-07): hunger/social/ease/love/purpose bars were retired in
        # needs.py (needs.NEEDS == ("energy",)); deal_bars deals active needs only.
        for bar, (lo, hi) in (("energy", (e_lo, e_hi)),):
            val = lv.get(bar)
            if val is None or not (lo <= int(val) <= hi):
                out_of_range.append((cid, bar, val, (lo, hi)))

    check("e.4 lord and league bars lie in dealt ranges for landing hour",
          len(out_of_range) == 0,
          f"out_of_range={out_of_range}")

    # =========================================================================
    # (f) Per-day wall time printed
    # =========================================================================
    avg_7d = sum(step_wall_times_7d) / max(1, len(step_wall_times_7d))
    avg_14d = sum(step_wall_times_14d) / max(1, len(step_wall_times_14d))
    print(
        "[span_probe] 7-day span per-day wall times (ms): "
        + ", ".join(f"{x:.1f}" for x in step_wall_times_7d)
        + f" (avg {avg_7d:.1f} ms/day)",
        flush=True,
    )
    print(
        "[span_probe] 14-day span per-day wall times (ms): "
        + ", ".join(f"{x:.1f}" for x in step_wall_times_14d)
        + f" (avg {avg_14d:.1f} ms/day)",
        flush=True,
    )
    check("f.1 per-day wall time recorded",
          len(step_wall_times_7d) == 7 and len(step_wall_times_14d) == 14)

    # =========================================================================
    # PART 2 — Phase 2A & 2B: Pursuits, Beats, Cap, Contest, Secrets, Minor Fence
    # =========================================================================
    import hashlib
    from db import (
        ages,
        idle_engine,
        officer_missions,
        skills,
        span_choice,
        span_pursuits,
        span_tables,
    )

    _REGARD_TABLES = {
        "opinion": "OPINION_OF",
        "trust": "TRUST_OF",
        "fear": "FEAR_OF",
        "attraction": "ATTRACTION_TO",
        "esteem": "ESTEEM_OF",
    }

    def _target_id(t):
        if isinstance(t, dict):
            return t.get("id") or t.get("cid")
        if isinstance(t, (list, tuple)) and t:
            return t[0]
        return str(t) if t else None

    def _entry_targets(entry):
        if not isinstance(entry, dict):
            return []
        raw = entry.get("targets") if entry.get("targets") is not None else (entry.get("people") or [])
        return [tid for tid in (_target_id(t) for t in raw) if tid]

    def _read_regard(conn, src, dst):
        out = {}
        for stat, tbl in _REGARD_TABLES.items():
            row = _one(
                conn,
                f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character {{id: $b}}) "
                f"RETURN r.score ORDER BY r.score",
                {"a": src, "b": dst},
            )
            out[stat] = int(row[0]) if row and row[0] is not None else 0
        return out

    def _zero_pair_regard(conn, a_cid, b_cid):
        for tbl in _REGARD_TABLES.values():
            conn.execute(
                f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character {{id: $b}}) SET r.score = 0",
                {"a": a_cid, "b": b_cid},
            )
            conn.execute(
                f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character {{id: $b}}) SET r.score = 0",
                {"a": b_cid, "b": a_cid},
            )

    def _half_away(v):
        """Half of v, away from zero, at least 1 where non-zero (two NPCs aiming at each other)."""
        if not v:
            return 0
        h = int(abs(v) * 0.5 + 0.5)
        return h if v > 0 else -h

    def _expected_pair_deltas(pursuit_id, band, days, *, actor_is_lord=False):
        spec = span_tables.PURSUITS[pursuit_id]
        if band in (span_tables.BAND_TRIUMPH, span_tables.BAND_SUCCESS, span_tables.BAND_MIXED):
            branch = spec.get("success") or {}
        elif band == span_tables.BAND_FAILURE:
            branch = spec.get("failure") or {}
        elif band == span_tables.BAND_DISASTER:
            branch = spec.get("disaster") or {}
        else:
            branch = {}
        raw_to = branch.get("to_actor") or {}
        raw_of = branch.get("of_actor") or {}
        exp_to = {
            st: (span_tables.scaled(raw_to[st], band, days) if st in raw_to else 0)
            for st in _REGARD_TABLES
        }
        exp_of = {
            st: (
                0
                if (actor_is_lord and st == "attraction")
                else (span_tables.scaled(raw_of[st], band, days) if st in raw_of else 0)
            )
            for st in _REGARD_TABLES
        }
        return exp_to, exp_of

    def _beat_records_from(conn, span_dict=None):
        candidates = []
        if isinstance(span_dict, dict):
            candidates.append(span_dict)
        st = span_engine.load(conn)
        if isinstance(st.get("open_span"), dict):
            candidates.append(st["open_span"])
        hist = st.get("history") or []
        if hist and isinstance(hist[-1], dict):
            candidates.append(hist[-1])
        for obj in candidates:
            for key in ("beat_log", "beats", "beat_records"):
                val = obj.get(key)
                if isinstance(val, list) and val and isinstance(val[0], dict):
                    return val
            for key in ("beat_log", "beats", "beat_records"):
                val = obj.get(key)
                if isinstance(val, list):
                    return val
        return []

    def _rec_pursuit(rec):
        return str(rec.get("pursuit") or rec.get("id") or rec.get("pursuit_id") or "")

    def _rec_actor(rec):
        return str(rec.get("actor") or rec.get("cid") or rec.get("actor_id") or "")

    def _rec_target(rec):
        return rec.get("target") if rec.get("target") is not None else rec.get("target_id")

    def _rec_day(rec):
        val = rec.get("beat") if rec.get("beat") is not None else rec.get("day")
        return int(val or 0)

    def _rec_band(rec):
        return str(rec.get("band") or "")

    # (g) g.0: lord_menu lists exactly span_tables.LORD_PURSUITS in order, with labels and families from span_tables, and NO "court"
    conn_p2 = reset_copy("copy_part2_contest")
    menu_init = span_pursuits.lord_menu(conn_p2, pid)
    menu_ids = [x.get("id") or x.get("pursuit") for x in menu_init]
    menu_labels = {(x.get("id") or x.get("pursuit")): x.get("label") for x in menu_init}
    menu_families = {(x.get("id") or x.get("pursuit")): x.get("family") for x in menu_init}
    expected_lord_ids = list(span_tables.LORD_PURSUITS)
    expected_labels = {p: span_tables.LORD_LABELS[p] for p in span_tables.LORD_PURSUITS}
    expected_families = {p: span_tables.LORD_FAMILY[p] for p in span_tables.LORD_PURSUITS}
    befriend_entry = next((x for x in menu_init if (x.get("id") or x.get("pursuit")) == "befriend"), None)
    known_targets = _entry_targets(befriend_entry)
    check(
        "g.0 lord_menu lists exactly span_tables.LORD_PURSUITS in order with labels and families and no 'court'",
        menu_ids == expected_lord_ids
        and "court" not in menu_ids
        and menu_labels == expected_labels
        and menu_families == expected_families
        and len(known_targets) >= 2,
        f"ids={menu_ids}, expected={expected_lord_ids}, labels={menu_labels}, families={menu_families}, targets={len(known_targets)}",
    )

    # g.1 — contest() unchanged by the contest_terms refactor: the pre-refactor
    # officer_missions (commit 1985aa9, before contest_terms) and the working one, same world, same missions.
    import importlib.util as _ilu, subprocess as _sp, tempfile as _tf
    _wt = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    _old_src = _sp.check_output(
        ["git", "-C", _wt, "show", "1985aa9:backend/db/officer_missions.py"]).decode("utf-8")
    _tmpd = _tf.mkdtemp(prefix="om_head_")
    _old_path = os.path.join(_tmpd, "officer_missions_head.py")
    open(_old_path, "w", encoding="utf-8").write(_old_src)
    _spec = _ilu.spec_from_file_location("db.officer_missions_head", _old_path)
    om_old = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(om_old)
    _foreign = [r[0] for r in _rows(
        conn_p2, "MATCH (t:TitleNode) WHERE NOT EXISTS { MATCH (:Character {id: $p})"
                 "-[:HOLDS_TITLE]->(t) } RETURN t.id ORDER BY t.id LIMIT 3", {"p": pid})]
    _same, _seen = True, []
    for _kind in ("embassy", "spy_on_realm", "fabricate_claim"):
        for _tid in _foreign:
            _m = {"id": f"mis_probe_{_kind}_{_tid}", "kind": _kind,
                  "officer_cid": known_targets[0], "owner_pid": pid,
                  "target_tid": _tid, "state": "running"}
            try:
                _a = om_old.contest(conn_p2, dict(_m))
                _b = officer_missions.contest(conn_p2, dict(_m))
            except Exception as _exc:
                _same = False
                _seen.append(f"{_kind}/{_tid}: {_exc}")
                continue
            # the odds WORD is not part of the contest: the span-odds epic (008c41f4) re-banded the
            # words ('less than even') on purpose; p, disc and every term must still agree
            _a = {k: v for k, v in (_a or {}).items() if k != "word"}
            _b = {k: v for k, v in (_b or {}).items() if k != "word"}
            if json.dumps(_a, sort_keys=True, default=str) != json.dumps(_b, sort_keys=True, default=str):
                _same = False
                _seen.append(f"{_kind}/{_tid}: {_a} != {_b}")
    check("g.1 contest() returns identical results before and after refactor",
          _same and bool(_foreign), "; ".join(_seen[:3]) or "no foreign title")

    # (h) 14-day span with three lord pursuits (befriend, flirt, train)
    _orig_roll_home_deed = getattr(span_pursuits, "roll_home_deed", None)
    try:
        if _orig_roll_home_deed is not None:
            span_pursuits.roll_home_deed = lambda *a, **kw: None

        conn_14p = reset_copy("copy_part2_14d_pursuits")
        skills.ensure_schema(conn_14p)
        menu_14p = span_pursuits.lord_menu(conn_14p, pid)
        bef_item_14 = next((x for x in menu_14p if (x.get("id") or x.get("pursuit")) == "befriend"), None)
        flirt_item_14 = next((x for x in menu_14p if (x.get("id") or x.get("pursuit")) == "flirt"), None)
        bef_targets = _entry_targets(bef_item_14)
        flirt_targets = _entry_targets(flirt_item_14)
        t_bef = bef_targets[0]
        t_flt = next((c for c in flirt_targets if c != t_bef), flirt_targets[0] if flirt_targets else bef_targets[1])

        # Zero existing regard scores on the two pairs so no score is near ±100 clamping
        _zero_pair_regard(conn_14p, t_bef, pid)
        _zero_pair_regard(conn_14p, t_flt, pid)
        martial_0 = skills.skill_of(conn_14p, pid, "martial")

        slots_3 = [
            {"pursuit": "befriend", "target": t_bef},
            {"pursuit": "flirt", "target": t_flt},
            {"pursuit": "train", "target": None},
        ]
        beg_14p = span_engine.begin(conn_14p, pid, 21, slots_3, all_wakes_off)
        check("h.1 21-day span with 3 lord pursuits (befriend, flirt, train) begins ok",
              bool(beg_14p.get("ok")), str(beg_14p))

        # Isolate the 3 lord pursuits from NPC picks so only the lord's beats move t_bef / t_flt edges
        st_14p = span_engine.load(conn_14p)
        if isinstance(st_14p.get("open_span"), dict):
            st_14p["open_span"]["league"] = []
            st_14p["open_span"]["npc_picks"] = {}
            span_engine.save(conn_14p, st_14p)
            span_choice._RESULTS.pop(st_14p["open_span"].get("id"), None)

        expected_beat_days_14 = span_tables.beat_days(21)
        # The engine caps each pair's net movement per stat per span at
        # span_tables.EDGE_SPAN_CAP; the expectation must clip the same way.
        _cum = {}

        def _cap_exp(exp, tag):
            out = {}
            for stat, v in exp.items():
                c = _cum.get((tag, stat), 0)
                lim = span_tables.EDGE_SPAN_CAP
                out[stat] = max(-lim - c, min(lim - c, v))
            return out

        def _note_act(act, tag):
            for stat, v in act.items():
                _cum[(tag, stat)] = _cum.get((tag, stat), 0) + v
        beat_days_seen = []
        beat_checks_mismatches = []
        lord_beats_seen = []
        last_14p = None

        for day_i in range(1, 22):
            bef_to_lord_pre = _read_regard(conn_14p, t_bef, pid)
            lord_to_bef_pre = _read_regard(conn_14p, pid, t_bef)
            flt_to_lord_pre = _read_regard(conn_14p, t_flt, pid)
            lord_to_flt_pre = _read_regard(conn_14p, pid, t_flt)
            bl_pre = len(_beat_records_from(conn_14p))

            last_14p = span_engine.step(conn_14p, pid)
            all_beats_now = _beat_records_from(conn_14p, last_14p.get("span"))
            if len(all_beats_now) > bl_pre:
                beat_days_seen.append(day_i)
                new_beats = [
                    r for r in all_beats_now[bl_pre:]
                    # the LORD's beats only: household souls may pursue the same ids
                    if _rec_actor(r) in ("", pid)
                ]
                lord_beats_seen.extend(new_beats)

                bef_to_lord_post = _read_regard(conn_14p, t_bef, pid)
                lord_to_bef_post = _read_regard(conn_14p, pid, t_bef)
                flt_to_lord_post = _read_regard(conn_14p, t_flt, pid)
                lord_to_flt_post = _read_regard(conn_14p, pid, t_flt)

                act_bef_to = {st: bef_to_lord_post[st] - bef_to_lord_pre[st] for st in _REGARD_TABLES}
                act_bef_of = {st: lord_to_bef_post[st] - lord_to_bef_pre[st] for st in _REGARD_TABLES}
                act_flt_to = {st: flt_to_lord_post[st] - flt_to_lord_pre[st] for st in _REGARD_TABLES}
                act_flt_of = {st: lord_to_flt_post[st] - lord_to_flt_pre[st] for st in _REGARD_TABLES}

                rec_bef = next((r for r in new_beats if _rec_pursuit(r) == "befriend"), None)
                rec_flt = next((r for r in new_beats if _rec_pursuit(r) == "flirt"), None)
                rec_trn = next((r for r in new_beats if _rec_pursuit(r) == "train"), None)

                if not rec_bef:
                    beat_checks_mismatches.append(f"day {day_i}: missing befriend beat in {new_beats}")
                else:
                    band_b = _rec_band(rec_bef)
                    exp_b_to, exp_b_of = _expected_pair_deltas("befriend", band_b, 14, actor_is_lord=True)
                    exp_b_to, exp_b_of = _cap_exp(exp_b_to, "b_to"), _cap_exp(exp_b_of, "b_of")
                    _note_act(act_bef_to, "b_to"); _note_act(act_bef_of, "b_of")
                    if band_b not in span_tables.BANDS or act_bef_to != exp_b_to or act_bef_of != exp_b_of:
                        beat_checks_mismatches.append(
                            f"day {day_i} befriend band={band_b}: act_to={act_bef_to} vs exp_to={exp_b_to}, "
                            f"act_of={act_bef_of} vs exp_of={exp_b_of}"
                        )

                if not rec_flt:
                    beat_checks_mismatches.append(f"day {day_i}: missing flirt beat in {new_beats}")
                else:
                    band_f = _rec_band(rec_flt)
                    exp_f_to, exp_f_of = _expected_pair_deltas("flirt", band_f, 14, actor_is_lord=True)
                    exp_f_to, exp_f_of = _cap_exp(exp_f_to, "f_to"), _cap_exp(exp_f_of, "f_of")
                    _note_act(act_flt_to, "f_to"); _note_act(act_flt_of, "f_of")
                    if band_f not in span_tables.BANDS or act_flt_to != exp_f_to or act_flt_of != exp_f_of:
                        beat_checks_mismatches.append(
                            f"day {day_i} flirt band={band_f}: act_to={act_flt_to} vs exp_to={exp_f_to}, "
                            f"act_of={act_flt_of} vs exp_of={exp_f_of}"
                        )

                if not rec_trn or _rec_band(rec_trn) not in span_tables.BANDS:
                    beat_checks_mismatches.append(f"day {day_i}: missing/invalid train beat in {new_beats}")

            if last_14p.get("wake") and not last_14p.get("done"):
                span_engine.carry_on(conn_14p, pid)

        martial_1 = skills.skill_of(conn_14p, pid, "martial")
        train_bands = [_rec_band(r) for r in lord_beats_seen if _rec_pursuit(r) == "train"]
        train_success_count = sum(
            1 for b in train_bands
            if b in (span_tables.BAND_TRIUMPH, span_tables.BAND_SUCCESS, span_tables.BAND_MIXED)
        )
        train_gain = martial_1 - martial_0

        check(
            "h.2 21-day span beats fall on span_tables.beat_days(21)",
            beat_days_seen == expected_beat_days_14
            and len(lord_beats_seen) == len(expected_beat_days_14) * 3,
            f"beat_days_seen={beat_days_seen}, expected={expected_beat_days_14}, lord_beats={len(lord_beats_seen)}",
        )
        check(
            "h.3 each beat's real edge deltas match span_tables.scaled in the right direction and nothing else moved",
            len(beat_checks_mismatches) == 0 and len(beat_days_seen) == len(expected_beat_days_14),
            "; ".join(beat_checks_mismatches) or "no beats recorded",
        )
        check(
            "h.4 train skill gain is at most +1 per span",
            0 <= train_gain <= 1
            and (train_gain == 0 if train_success_count == 0 else train_gain <= 1),
            f"martial_0={martial_0}, martial_1={martial_1}, train_bands={train_bands}",
        )

        # (i) ±EDGE_SPAN_CAP holds over a 30-day span with two slots on the same target
        conn_cap = reset_copy("copy_part2_30d_cap")
        skills.ensure_schema(conn_cap)
        menu_cap = span_pursuits.lord_menu(conn_cap, pid)
        bef_cap_ids = _entry_targets(next((x for x in menu_cap if (x.get("id") or x.get("pursuit")) == "befriend"), None))
        wf_cap_ids = _entry_targets(next((x for x in menu_cap if (x.get("id") or x.get("pursuit")) == "win_favour"), None))
        t_cap = next((c for c in bef_cap_ids if c in wf_cap_ids), bef_cap_ids[0])

        # Ensure lord has gold for win_favour and max diplomacy so beats succeed and push raw opinion > EDGE_SPAN_CAP
        conn_cap.execute(
            "MATCH (:Character {id: $pid})-[:HOLDS_TITLE]->(t:TitleNode) SET t.gold = 500",
            {"pid": pid},
        )
        conn_cap.execute(
            "MATCH (c:Character {id: $cid}) SET c.diplomacy = 20",
            {"cid": pid},
        )
        conn_cap.execute(
            "MATCH (c:Character {id: $cid}) SET c.diplomacy = 0",
            {"cid": t_cap},
        )
        _zero_pair_regard(conn_cap, t_cap, pid)
        cap_before = _read_regard(conn_cap, t_cap, pid)

        slots_cap = [{"pursuit": "befriend", "target": t_cap}, {"pursuit": "befriend", "target": t_cap}]
        beg_cap = span_engine.begin(conn_cap, pid, 30, slots_cap, all_wakes_off)
        if not beg_cap.get("ok") and t_cap in wf_cap_ids:
            slots_cap = [{"pursuit": "befriend", "target": t_cap}, {"pursuit": "win_favour", "target": t_cap}]
            beg_cap = span_engine.begin(conn_cap, pid, 30, slots_cap, all_wakes_off)

        st_cap = span_engine.load(conn_cap)
        if isinstance(st_cap.get("open_span"), dict):
            st_cap["open_span"]["league"] = []
            st_cap["open_span"]["npc_picks"] = {}
            span_engine.save(conn_cap, st_cap)
            span_choice._RESULTS.pop(st_cap["open_span"].get("id"), None)

        # Measure per-beat regard deltas (as h.3 does) so unrelated non-beat household events
        # (e.g. a day-25 wedding feast in feasts.on_wedding — 2026-12-07) do not mask the
        # span's ±EDGE_SPAN_CAP enforcement on the pursuit beats themselves.
        last_cap = None
        cap_beat_days = []
        bl_cap_prev = 0
        beat_cap_deltas = {st: 0 for st in _REGARD_TABLES}
        for day_i in range(1, 31):
            reg_pre_cap = _read_regard(conn_cap, t_cap, pid)
            last_cap = span_engine.step(conn_cap, pid)
            beats_cap_now = _beat_records_from(conn_cap, last_cap.get("span"))
            if len(beats_cap_now) > bl_cap_prev:
                cap_beat_days.append(day_i)
                bl_cap_prev = len(beats_cap_now)
                reg_post_cap = _read_regard(conn_cap, t_cap, pid)
                for st in _REGARD_TABLES:
                    beat_cap_deltas[st] += reg_post_cap[st] - reg_pre_cap[st]
            if last_cap.get("wake") and not last_cap.get("done"):
                span_engine.carry_on(conn_cap, pid)

        cap_beats = [
            r for r in _beat_records_from(conn_cap, last_cap.get("span"))
            if _rec_target(r) == t_cap
        ]
        raw_uncapped_to = {st: 0 for st in _REGARD_TABLES}
        capped_expected_to = {st: 0 for st in _REGARD_TABLES}
        for r in cap_beats:
            p_id = _rec_pursuit(r)
            b_id = _rec_band(r)
            if p_id in span_tables.PURSUITS and b_id in span_tables.BANDS:
                e_to, _ = _expected_pair_deltas(p_id, b_id, 30, actor_is_lord=True)
                for st in _REGARD_TABLES:
                    raw_uncapped_to[st] += e_to[st]
                    capped_expected_to[st] = max(
                        -span_tables.EDGE_SPAN_CAP,
                        min(span_tables.EDGE_SPAN_CAP, capped_expected_to[st] + e_to[st]),
                    )
        actual_cap_deltas = beat_cap_deltas
        check(
            "i.1 ±EDGE_SPAN_CAP holds over a 30-day span with two slots on the same target",
            bool(beg_cap.get("ok"))
            and cap_beat_days == span_tables.beat_days(30)
            and raw_uncapped_to["opinion"] > span_tables.EDGE_SPAN_CAP
            and actual_cap_deltas["opinion"] == span_tables.EDGE_SPAN_CAP
            and actual_cap_deltas == capped_expected_to
            and all(abs(v) <= span_tables.EDGE_SPAN_CAP for v in actual_cap_deltas.values()),
            f"beg={beg_cap.get('ok')}, beat_days={cap_beat_days}, raw_uncapped={raw_uncapped_to}, "
            f"capped_expected={capped_expected_to}, actual={actual_cap_deltas}",
        )

        # (k) An NPC flirt at the lord moves only HER edges toward him (the lord's ATTRACTION_TO edges toward her are untouched)
        conn_k = reset_copy("copy_part2_npc_flirt")
        npc_flirter = t_flt
        _zero_pair_regard(conn_k, npc_flirter, pid)
        conn_k.execute(
            "MATCH (:Character {id: $p})-[r:ATTRACTION_TO]->(:Character {id: $n}) DELETE r",
            {"p": pid, "n": npc_flirter},
        )
        npc_to_lord_k0 = _read_regard(conn_k, npc_flirter, pid)
        lord_to_npc_k0 = _read_regard(conn_k, pid, npc_flirter)

        beg_k = span_engine.begin(conn_k, pid, 7, [], all_wakes_off)
        st_k = span_engine.load(conn_k)
        if isinstance(st_k.get("open_span"), dict):
            st_k["open_span"]["league"] = [npc_flirter]
            st_k["open_span"]["npc_picks"] = {npc_flirter: {"pursuit": "flirt", "target": pid}}
            span_engine.save(conn_k, st_k)
            span_choice._RESULTS.pop(st_k["open_span"].get("id"), None)

        last_k = None
        for _ in range(7):
            last_k = span_engine.step(conn_k, pid)
            if last_k.get("wake") and not last_k.get("done"):
                span_engine.carry_on(conn_k, pid)

        beats_k = _beat_records_from(conn_k, last_k.get("span"))
        rec_k = next(
            (r for r in beats_k if _rec_actor(r) == npc_flirter or _rec_pursuit(r) in ("flirt", "flirt_at_lord")),
            None,
        )
        band_k = _rec_band(rec_k) if rec_k else ""
        exp_k_to_actor, exp_k_of_actor = (
            _expected_pair_deltas("flirt_at_lord", band_k, 7, actor_is_lord=False)
            if band_k in span_tables.BANDS
            else ({}, {})
        )
        npc_to_lord_k1 = _read_regard(conn_k, npc_flirter, pid)
        lord_to_npc_k1 = _read_regard(conn_k, pid, npc_flirter)
        act_npc_to_lord = {st: npc_to_lord_k1[st] - npc_to_lord_k0[st] for st in _REGARD_TABLES}
        act_lord_to_npc = {st: lord_to_npc_k1[st] - lord_to_npc_k0[st] for st in _REGARD_TABLES}
        lord_attr_row = _one(
            conn_k,
            "MATCH (:Character {id: $p})-[r:ATTRACTION_TO]->(:Character {id: $n}) RETURN r.score ORDER BY r.score",
            {"p": pid, "n": npc_flirter},
        )
    finally:
        if _orig_roll_home_deed is not None:
            span_pursuits.roll_home_deed = _orig_roll_home_deed

    # (j) A replayed span (second fresh copy) is byte-identical in span_state, including beats and bands
    conn_rep1 = reset_copy("copy_part2_replay_1")
    beg_r1 = span_engine.begin(conn_rep1, pid, 7, [{"pursuit": "befriend", "target": t_bef}], all_wakes_off)
    steps_r1 = []
    for _ in range(7):
        sr = span_engine.step(conn_rep1, pid)
        steps_r1.append(sr)
        if sr.get("wake") and not sr.get("done"):
            span_engine.carry_on(conn_rep1, pid)
    raw_r1 = _one(conn_rep1, "MATCH (g:GameState) RETURN g.span_state")[0]
    beats_r1 = _beat_records_from(conn_rep1, steps_r1[-1].get("span"))
    bands_r1 = [(_rec_actor(r), _rec_pursuit(r), _rec_day(r), _rec_band(r)) for r in beats_r1]
    snap_rep1 = _outside_household_snapshot(conn_rep1, household_cids, fort_id)

    conn_rep2 = reset_copy("copy_part2_replay_2")
    beg_r2 = span_engine.begin(conn_rep2, pid, 7, [{"pursuit": "befriend", "target": t_bef}], all_wakes_off)
    steps_r2 = []
    for _ in range(7):
        sr = span_engine.step(conn_rep2, pid)
        steps_r2.append(sr)
        if sr.get("wake") and not sr.get("done"):
            span_engine.carry_on(conn_rep2, pid)
    raw_r2 = _one(conn_rep2, "MATCH (g:GameState) RETURN g.span_state")[0]
    beats_r2 = _beat_records_from(conn_rep2, steps_r2[-1].get("span"))
    bands_r2 = [(_rec_actor(r), _rec_pursuit(r), _rec_day(r), _rec_band(r)) for r in beats_r2]

    check(
        "j.1 replayed span on second fresh copy is byte-identical in span_state, including beats and bands",
        bool(raw_r1)
        and raw_r1 == raw_r2
        and len(beats_r1) >= 2
        and beats_r1 == beats_r2
        and bands_r1 == bands_r2
        and all(b in span_tables.BANDS for _, _, _, b in bands_r1)
        and json.dumps(steps_r1, sort_keys=True, default=str) == json.dumps(steps_r2, sort_keys=True, default=str),
        (lambda _s1, _s2: (
            f"raw_eq={raw_r1 == raw_r2}, beats_eq={beats_r1 == beats_r2}, "
            f"bands_eq={bands_r1 == bands_r2}, "
            f"bad_bands={[b for _, _, _, b in bands_r1 if b not in span_tables.BANDS]}, "
            f"steps_eq={_s1 == _s2}, first_step_diff="
            + next((f"day{i+1}: {a[:300]} || {b[:300]}" for i, (a, b) in enumerate(zip(
                [json.dumps(x, sort_keys=True, default=str) for x in steps_r1],
                [json.dumps(x, sort_keys=True, default=str) for x in steps_r2])) if a != b), "none")
        ))(json.dumps(steps_r1, sort_keys=True, default=str),
           json.dumps(steps_r2, sort_keys=True, default=str)),
    )

    check(
        "k.1 NPC flirt at the lord: the DICE move no regard in either direction (the lord's answer does, user 11-04); lord's ATTRACTION_TO untouched",
        rec_k is not None
        and band_k in span_tables.BANDS
        and not any(act_npc_to_lord.values())
        and not any(act_lord_to_npc.values())
        and lord_attr_row is None,
        f"rec_k={rec_k}, act_npc_to_lord={act_npc_to_lord}, exp_of_actor={exp_k_of_actor}, "
        f"act_lord_to_npc={act_lord_to_npc}, lord_attr_row={lord_attr_row}",
    )

    # (l) A minor, and a soul with NO dob, is never offered flirt in lord_menu nor in span_choice.menu_for
    conn_min = reset_copy("copy_part2_minor")
    minor_cid = bef_targets[0]
    nodob_cid = bef_targets[1]
    adult_cid = bef_targets[2] if len(bef_targets) >= 3 else next(
        c for c in known_targets if c not in (minor_cid, nodob_cid)
    )
    conn_min.execute(
        "MATCH (c:Character {id: $cid}) SET c.dob = date('1058-05-01')",
        {"cid": minor_cid},
    )
    conn_min.execute(
        "MATCH (c:Character {id: $cid}) SET c.dob = NULL",
        {"cid": nodob_cid},
    )
    # Ensure adult_cid has HAS_MET with minor_cid and nodob_cid so only the minor/no-dob fence excludes them
    for other_c in (minor_cid, nodob_cid):
        if not _one(
            conn_min,
            "MATCH (:Character {id: $a})-[:HAS_MET]-(:Character {id: $b}) RETURN 1",
            {"a": adult_cid, "b": other_c},
        ):
            conn_min.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
                {"a": adult_cid, "b": other_c},
            )

    menu_min = span_pursuits.lord_menu(conn_min, pid)
    lord_flirt_entry = next((x for x in menu_min if (x.get("id") or x.get("pursuit")) == "flirt"), None)
    lord_flirt_targets = _entry_targets(lord_flirt_entry)
    lord_bef_entry = next((x for x in menu_min if (x.get("id") or x.get("pursuit")) == "befriend"), None)
    lord_bef_targets = _entry_targets(lord_bef_entry)

    npc_minor_menu = span_choice.menu_for(
        conn_min, minor_cid, {"id": "spn_m", "days": 7},
        league_cids=[adult_cid, minor_cid, nodob_cid], lord_id=pid,
    )
    npc_nodob_menu = span_choice.menu_for(
        conn_min, nodob_cid, {"id": "spn_m", "days": 7},
        league_cids=[adult_cid, minor_cid, nodob_cid], lord_id=pid,
    )
    npc_adult_menu = span_choice.menu_for(
        conn_min, adult_cid, {"id": "spn_m", "days": 7},
        league_cids=[adult_cid, minor_cid, nodob_cid], lord_id=pid,
    )
    minor_menu_ids = [item.get("id") or item.get("pursuit") for item in npc_minor_menu]
    nodob_menu_ids = [item.get("id") or item.get("pursuit") for item in npc_nodob_menu]
    adult_flirt_targets = [
        tid
        for item in npc_adult_menu
        if (item.get("id") or item.get("pursuit")) == "flirt"
        for tid in _entry_targets(item)
    ]
    adult_bef_targets = [
        tid
        for item in npc_adult_menu
        if (item.get("id") or item.get("pursuit")) == "befriend"
        for tid in _entry_targets(item)
    ]

    check(
        "l.1 minor and soul with NULL dob are never offered flirt in lord_menu nor in span_choice.menu_for",
        minor_cid in lord_bef_targets
        and nodob_cid in lord_bef_targets
        and minor_cid not in lord_flirt_targets
        and nodob_cid not in lord_flirt_targets
        and "flirt" not in minor_menu_ids
        and "flirt" not in nodob_menu_ids
        and minor_cid not in adult_flirt_targets
        and nodob_cid not in adult_flirt_targets
        and (minor_cid in adult_bef_targets or nodob_cid in adult_bef_targets),
        f"lord_flirt={lord_flirt_targets}, minor_menu={minor_menu_ids}, nodob_menu={nodob_menu_ids}, "
        f"adult_flirt={adult_flirt_targets}, adult_bef={adult_bef_targets}",
    )

    # (m) The home deed roll leaves off_screen_engine's deeds outside the household identical to plain waiting
    check(
        "m.1 home deed roll leaves off_screen_engine's deeds outside the household identical to plain waiting",
        len(snap_tick["off_screen.deeds"]) > 0
        and snap_tick["off_screen.deeds"] == snap_span1["off_screen.deeds"]
        and snap_tick["off_screen.deeds"] == snap_rep1["off_screen.deeds"]
        and snap_tick["off_screen.game_state"] == snap_rep1["off_screen.game_state"],
        f"tick_deeds={len(snap_tick['off_screen.deeds'])}, span1_deeds={len(snap_span1['off_screen.deeds'])}, "
        f"rep1_deeds={len(snap_rep1['off_screen.deeds'])}",
    )

    # (n) An unfound secret pursuit (undermine that did not end in disaster) is absent from the chronicle sections
    conn_sec = reset_copy("copy_part2_secret")
    skills.ensure_schema(conn_sec)
    npc_actor = t_bef
    npc_victim = t_flt
    # Set npc_actor intrigue=20 and npc_victim intrigue=0 so p=0.95 and margin=(p - roll) >= -0.05 > -0.35 (never disaster)
    conn_sec.execute(
        "MATCH (c:Character {id: $cid}) SET c.intrigue = 20",
        {"cid": npc_actor},
    )
    conn_sec.execute(
        "MATCH (c:Character {id: $cid}) SET c.intrigue = 0",
        {"cid": npc_victim},
    )
    actor_name_sec = span_engine._name(conn_sec, npc_actor)
    victim_name_sec = span_engine._name(conn_sec, npc_victim)

    beg_sec = span_engine.begin(conn_sec, pid, 7, [], all_wakes_off)
    st_sec = span_engine.load(conn_sec)
    if isinstance(st_sec.get("open_span"), dict):
        st_sec["open_span"]["league"] = [npc_actor]
        st_sec["open_span"]["npc_picks"] = {npc_actor: {"pursuit": "undermine", "target": npc_victim}}
        span_engine.save(conn_sec, st_sec)
        span_choice._RESULTS.pop(st_sec["open_span"].get("id"), None)

    last_sec = None
    for _ in range(7):
        last_sec = span_engine.step(conn_sec, pid)
        if last_sec.get("wake") and not last_sec.get("done"):
            span_engine.carry_on(conn_sec, pid)

    closed_sec = last_sec.get("span") or {}
    beats_sec = _beat_records_from(conn_sec, closed_sec)
    rec_sec = next(
        (r for r in beats_sec if _rec_actor(r) == npc_actor and _rec_pursuit(r) == "undermine"),
        None,
    )
    chron_sec = (span_engine.chronicle(conn_sec, closed_sec.get("id")) or {}).get("chronicle") or closed_sec
    sec_lines = (
        list(chron_sec.get("pursuits") or [])
        + list(chron_sec.get("house") or [])
        + list(chron_sec.get("realm") or [])
        + list(chron_sec.get("world") or [])
    )
    undermine_leaked = [
        ln for ln in sec_lines
        if (actor_name_sec and actor_name_sec in str(ln))
        or (rec_sec and rec_sec.get("line") and str(rec_sec.get("line")) == str(ln))
    ]
    check(
        "n.1 unfound secret pursuit (undermine not ending in disaster) is absent from chronicle sections",
        rec_sec is not None
        and _rec_band(rec_sec) in span_tables.BANDS
        and _rec_band(rec_sec) != span_tables.BAND_DISASTER
        and len(undermine_leaked) == 0,
        f"rec_sec={rec_sec}, leaked={undermine_leaked}, house={chron_sec.get('house')}, pursuits={chron_sec.get('pursuits')}",
    )

    # (o) idle_engine.IDLE_STATIC_RULES sha256 pin: the span work must leave the idle
    # engine's static (cached) system prefix byte-identical. Re-pinned 2026-12-07 after
    # S1b 53e46e9f hunger wording cleanup (was 443b8f57f310d0af), matching
    # idle_plot_knowledge_probe.
    sha_actual = hashlib.sha256(idle_engine.IDLE_STATIC_RULES.encode("utf-8")).hexdigest()
    print(f"[span_probe] IDLE_STATIC_RULES sha256={sha_actual}", flush=True)
    check(
        "o.1 IDLE_STATIC_RULES sha256 starts with f934a980eff4b21d",
        sha_actual.startswith("f934a980eff4b21d"),
        f"actual={sha_actual}",
    )

    # =========================================================================
    # PART 3: Exhaustive pursuit x band verification, memories, chronicle
    # paragraph stubbing, and mid-span lord_dead wake (p.1 - p.5)
    # =========================================================================
    import contextlib
    import inspect
    import io
    from types import SimpleNamespace
    from db import (
        death_engine,
        deeds as _deeds_mod,
        drama_engine as _de_p3,
        finance_engine as _fe_p3,
        finance_works as _fw_p3,
        household_generator as _hg_p3,
        justice_engine as _je_p3,
        romance_engine as _re_p3,
        skills as _skills_p3,
        temp_traits_engine as _tte_p3,
    )

    def _call_resolve_beat_forced(
        conn_arg,
        span_obj,
        actor_cid,
        slot_arg,
        beat_day,
        forced_band,
        *,
        pursuit=None,
        target=None,
    ):
        orig_st_band = getattr(span_tables, "band_of", None)
        orig_sp_band = getattr(span_pursuits, "band_of", None)
        forced_fn = lambda margin, risky, _b=forced_band: _b
        buf = io.StringIO()
        exc_caught = None
        rec_out = None
        try:
            if orig_st_band is not None:
                span_tables.band_of = forced_fn
            if orig_sp_band is not None:
                span_pursuits.band_of = forced_fn
            sig = inspect.signature(span_pursuits.resolve_beat)
            extra_kw = {"pursuit": pursuit, "target": target}
            if "force_band" in sig.parameters:
                extra_kw["force_band"] = forced_band
            elif "band" in sig.parameters:
                extra_kw["band"] = forced_band
            with contextlib.redirect_stdout(buf):
                rec_out = span_pursuits.resolve_beat(
                    conn_arg, span_obj, actor_cid, slot_arg, beat_day, **extra_kw
                )
        except Exception as exc:
            print(f"[span_probe] _call_resolve_beat_forced skipped: {exc}")
            exc_caught = exc
        finally:
            if orig_st_band is not None:
                span_tables.band_of = orig_st_band
            if orig_sp_band is not None:
                span_pursuits.band_of = orig_sp_band
        captured_out = buf.getvalue()
        if captured_out:
            sys.stdout.write(captured_out)
            sys.stdout.flush()
        return rec_out, exc_caught, captured_out

    def _char_stat(conn_arg, cid_arg, col_name):
        r = _one(
            conn_arg,
            f"MATCH (c:Character {{id: $c}}) RETURN coalesce(c.{col_name}, 0) ORDER BY c.id LIMIT 1",
            {"c": cid_arg},
        )
        return int(r[0] or 0) if r else 0

    def _set_char_stat(conn_arg, cid_arg, col_name, val):
        conn_arg.execute(
            f"MATCH (c:Character {{id: $c}}) SET c.{col_name} = $v",
            {"c": cid_arg, "v": int(val)},
        )

    def _title_gold_of(conn_arg, pid_arg):
        r = _one(
            conn_arg,
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE t.tier = 'Count' RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1",
            {"p": pid_arg},
        )
        if not r:
            r = _one(
                conn_arg,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1",
                {"p": pid_arg},
            )
        return (str(r[0]), int(r[1] or 0)) if r else ("", 0)

    def _set_title_gold(conn_arg, tid_arg, val):
        if tid_arg:
            conn_arg.execute(
                "MATCH (t:TitleNode {id: $t}) SET t.gold = $v",
                {"t": tid_arg, "v": int(val)},
            )

    def _deed_count(conn_arg):
        _deeds_mod.ensure_schema(conn_arg)
        r = _one(conn_arg, "MATCH (d:Deed) RETURN count(d)")
        return int(r[0] or 0) if r else 0

    # -------------------------------------------------------------------------
    # (p.1) Every lord pursuit in span_tables.LORD_PURSUITS x every valid band
    # -------------------------------------------------------------------------
    conn_p1 = reset_copy("p1_lord_pursuits")
    _skills_p3.ensure_schema(conn_p1)
    _fe_p3.ensure_schema(conn_p1)
    _je_p3.ensure_schema(conn_p1)
    _deeds_mod.ensure_schema(conn_p1)

    d_p1, t_p1 = span_engine._clock(conn_p1)
    start_day_p1 = d_p1.toordinal()
    now_min_p1 = (start_day_p1 + 7) * 1440 + 12 * 60
    league_p1 = span_engine._league_cids(conn_p1, pid, start_day_p1 * 1440 + int(t_p1))
    fort_souls_p1 = [c for c in span_pursuits._fort_souls(conn_p1, fort_id) if c != pid]
    if not league_p1:
        league_p1 = fort_souls_p1[:6]

    lord_menu_p1 = {item["id"]: item for item in span_pursuits.lord_menu(conn_p1, pid, 7)}
    bef_targets_p1 = _entry_targets(lord_menu_p1.get("befriend"))
    flirt_targets_p1 = _entry_targets(lord_menu_p1.get("flirt"))
    default_target_p1 = bef_targets_p1[0] if bef_targets_p1 else (league_p1[0] if league_p1 else fort_souls_p1[0])
    flirt_target_p1 = flirt_targets_p1[0] if flirt_targets_p1 else default_target_p1

    # Ensure lord has at least one living child and kin for `family`, and a chaplain for `devotion`
    kin_ids_p1 = sorted(span_pursuits._family_ids_of(conn_p1, pid) - {pid})
    children_p1 = [
        str(r[0])
        for r in _rows(
            conn_p1,
            "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(ch:Character) "
            "WHERE coalesce(ch.is_dead, false) = false RETURN ch.id ORDER BY ch.id",
            {"p": pid},
        )
        if r and r[0]
    ]
    if not children_p1 and fort_souls_p1:
        adopt_cid = next(
            (c for c in reversed(fort_souls_p1) if c not in (default_target_p1, flirt_target_p1)),
            fort_souls_p1[-1],
        )
        conn_p1.execute(
            "MATCH (p:Character {id: $p}), (ch:Character {id: $c}) "
            "CREATE (p)-[:IS_PARENT_OF]->(ch)",
            {"p": pid, "c": adopt_cid},
        )
        children_p1 = [adopt_cid]
        kin_ids_p1 = sorted(span_pursuits._family_ids_of(conn_p1, pid) - {pid})

    # Ensure at least one direct vassal ruler for `hold_court`
    vassals_p1 = span_pursuits._direct_vassal_rulers_of_lord(conn_p1, pid)
    if not vassals_p1:
        lord_tid_p1, _ = _title_gold_of(conn_p1, pid)
        sub_r = _one(
            conn_p1,
            "MATCH (v:Character)-[:HOLDS_TITLE]->(sub:TitleNode) "
            "WHERE v.id <> $p AND coalesce(v.is_dead, false) = false "
            "RETURN v.id, sub.id ORDER BY v.id, sub.id LIMIT 1",
            {"p": pid},
        )
        if sub_r and lord_tid_p1:
            conn_p1.execute(
                "MATCH (sub:TitleNode {id: $sub}), (lt:TitleNode {id: $lt}) "
                "CREATE (sub)-[:DE_FACTO_VASSAL_OF]->(lt)",
                {"sub": str(sub_r[1]), "lt": lord_tid_p1},
            )
            vassals_p1 = span_pursuits._direct_vassal_rulers_of_lord(conn_p1, pid)

    chaplain_p1 = None
    for fcid in fort_souls_p1:
        cinfo = span_pursuits._char_info(conn_p1, fcid)
        if cinfo and ({"chaplain", "priest"} & {str(r).lower() for r in cinfo["roles"]}):
            chaplain_p1 = fcid
            break

    county_id_p1 = _je_p3.county_of(conn_p1, fort_id) if fort_id else None
    lord_tid_p1, _ = _title_gold_of(conn_p1, pid)
    targeted_lord_pursuits = {"befriend", "win_favour", "flirt", "undermine"}

    for pur_id in span_tables.LORD_PURSUITS:
        if pur_id in ("try_for_baby", "be_intimate"):
            continue    # a partner target and keyed conception rolls: span_baby_probe owns them (11-05)
        spec = span_tables.PURSUITS[pur_id]
        valid_bands = [
            b for b in span_tables.BANDS
            if b != span_tables.BAND_DISASTER or spec.get("risky")
        ]
        for band in valid_bands:
            if pur_id in targeted_lord_pursuits:
                target_cid = flirt_target_p1 if pur_id == "flirt" else default_target_p1
            else:
                target_cid = None

            # Reset baseline state before calling resolve_beat
            if target_cid:
                _zero_pair_regard(conn_p1, target_cid, pid)
            for fcid in set(fort_souls_p1) | set(league_p1) | set(kin_ids_p1) | set(vassals_p1):
                _zero_pair_regard(conn_p1, fcid, pid)
                if target_cid and fcid != target_cid:
                    _zero_pair_regard(conn_p1, fcid, target_cid)

            _set_char_stat(conn_p1, pid, "stress", 50)
            _set_char_stat(conn_p1, pid, "piety", 20)
            _set_char_stat(conn_p1, pid, "health", 60)
            _set_char_stat(conn_p1, pid, "gold", 1000)
            _set_title_gold(conn_p1, lord_tid_p1, 1000)
            # each band is a fresh feast (scarcity P4): forget the feasts the earlier bands held
            # today, or the one feast mechanic refuses a second one the same day and halves the
            # league's gain for a repeat inside 90 days
            try:
                from db import finance_engine as _fe_p1
                _fin_p1 = _fe_p1._load_state(conn_p1)
                (_fin_p1.get("sinks") or {}).get("hist", {}).pop(pid, None)
                _fe_p1._save_state(conn_p1, _fin_p1)
            except Exception as _exc_p1:
                print(f"[span_probe] feast history reset skipped: {_exc_p1}")
            for sk_col in _skills_p3.SKILLS:
                _set_char_stat(conn_p1, pid, sk_col, 5)
            for ch_id in children_p1:
                for sk_col in _skills_p3.SKILLS:
                    _set_char_stat(conn_p1, ch_id, sk_col, 5)
            if target_cid:
                _set_char_stat(conn_p1, target_cid, "gold", 500)

            _tte_p3.remove_temp_trait(conn_p1, pid, "Wounded")

            if pur_id == "hold_court" and county_id_p1:
                fst = _fe_p3._load_state(conn_p1)
                unrest_map = fst.setdefault("unrest", {})
                unrest_map[county_id_p1] = 20.0
                if lord_tid_p1:
                    unrest_map[lord_tid_p1] = 20.0
                _fe_p3._save_state(conn_p1, fst)
                case_ev_id = f"ev_hc_{band}"
                conn_p1.execute("MATCH (cs:CaseNode) DETACH DELETE cs")
                _je_p3.mint_case(
                    conn_p1,
                    case_ev_id,
                    "theft",
                    accused_id=fort_souls_p1[0],
                    victim_id=fort_souls_p1[1] if len(fort_souls_p1) > 1 else pid,
                    fort_id=fort_id,
                    county_id=county_id_p1,
                    minted_minute=now_min_p1 - 120,
                    court="hall",
                    state="accused",
                )

            if pur_id == "oversee_works" and county_id_p1:
                blob_w = _fw_p3._county_blob(conn_p1, county_id_p1)
                w_state = _fw_p3.works_of(blob_w)
                w_state["active"] = {
                    "key": "fishpond",
                    "title_id": lord_tid_p1,
                    "started_day": start_day_p1,
                    "weeks_done": 0,
                    "months_left": 2,
                    "corvee": False,
                    "stalled_weeks": 0,
                }
                _fw_p3._save_works(conn_p1, county_id_p1, w_state, blob_w)

            if pur_id == "drill":
                fst = _fe_p3._load_state(conn_p1)
                fst["drill_until"] = {}
                _fe_p3._save_state(conn_p1, fst)

            deeds_before = _deed_count(conn_p1)
            slot_entry = {"slot": 0, "pursuit": pur_id, "target": target_cid or ""}
            span_obj = {
                "id": f"spn_p1_{pur_id}_{band}",
                "pid": pid,
                "lord_id": pid,
                "fort_id": fort_id,
                "league": list(league_p1),
                # each feast band on its own day (scarcity P4): the one feast mechanic keys its
                # coin by host+day, so a second feast the same day is a replay and pays nothing
                "start_day": start_day_p1 + (100 * valid_bands.index(band) if pur_id == "feast" else 0),
                "start_min": int(t_p1),
                "days": 7,
                "done": 7,
                "slots": [slot_entry],
                "npc_picks": {},
                "edge_totals": {},
                "skill_gains": {},
                "beat_log": [],
                "petitions": [],
                "flirt_triumphs": [],
                "home_deeds_count": 0,
                "home_deed_lines": [],
                "wakes": dict(all_wakes_off),
                "headlines": [],
                "wake": None,
                "status": "open",
                "prisoner": False,
            }
            rec, exc, cap_out = _call_resolve_beat_forced(
                conn_p1,
                span_obj,
                pid,
                0,
                7,
                band,
                pursuit=pur_id,
                target=target_cid,
            )

            # Check (a) no exception, (b) no skip log line, and band matched
            no_exc = exc is None and isinstance(rec, dict) and not rec.get("skipped")
            no_skip_log = "skipped:" not in cap_out
            band_ok = isinstance(rec, dict) and rec.get("band") == band

            # Check (c) graph / state effect matches span_tables.PURSUITS[pur_id]
            eff_ok = False
            eff_detail = ""
            is_pos = band in (
                span_tables.BAND_TRIUMPH,
                span_tables.BAND_SUCCESS,
                span_tables.BAND_MIXED,
            )
            if no_exc:
                if pur_id == "befriend":
                    reg = _read_regard(conn_p1, target_cid, pid)
                    op_now, tr_now = reg["opinion"], reg["trust"]
                    if is_pos:
                        exp_op = span_tables.scaled(6, band, 7)
                        exp_tr = span_tables.scaled(3, band, 7)
                        eff_ok = op_now == exp_op and tr_now == exp_tr
                        eff_detail = f"op={op_now} (exp {exp_op}), tr={tr_now} (exp {exp_tr})"
                    else:
                        exp_op = span_tables.scaled(-2, band, 7)
                        eff_ok = op_now == exp_op
                        eff_detail = f"op={op_now} (exp {exp_op})"
                elif pur_id == "win_favour":
                    lord_g = _char_stat(conn_p1, pid, "gold")
                    targ_g = _char_stat(conn_p1, target_cid, "gold")
                    reg = _read_regard(conn_p1, target_cid, pid)
                    op_now, es_now = reg["opinion"], reg["esteem"]
                    gold_ok = lord_g == 760 and targ_g == 740
                    if is_pos:
                        exp_op = span_tables.scaled(8, band, 7)
                        exp_es = span_tables.scaled(4, band, 7)
                        eff_ok = gold_ok and op_now == exp_op and es_now == exp_es
                        eff_detail = f"lord_gold={lord_g}, targ_gold={targ_g}, op={op_now}/{exp_op}, es={es_now}/{exp_es}"
                    else:
                        eff_ok = gold_ok and op_now == 0 and es_now == 0
                        eff_detail = f"lord_gold={lord_g}, targ_gold={targ_g}, op={op_now}, es={es_now}"
                elif pur_id == "flirt":
                    at_now = _read_regard(conn_p1, target_cid, pid)["attraction"]
                    exp_at = span_tables.scaled(6 if is_pos else -4, band, 7)
                    eff_ok = at_now == exp_at
                    eff_detail = f"attraction={at_now} (exp {exp_at})"
                elif pur_id == "undermine":
                    if is_pos:
                        exp_op = span_tables.scaled(-5, band, 7)
                        acqs = (rec.get("effects") or {}).get("acquaintances") or []
                        acq_ops = [_read_regard(conn_p1, a, target_cid)["opinion"] for a in acqs]
                        eff_ok = 1 <= len(acqs) <= 3 and all(v == exp_op for v in acq_ops)
                        eff_detail = f"acqs={acqs}, acq_ops={acq_ops} (exp {exp_op})"
                    elif band == span_tables.BAND_FAILURE:
                        eff_ok = _read_regard(conn_p1, target_cid, pid)["opinion"] == 0
                        eff_detail = "failure no-op"
                    elif band == span_tables.BAND_DISASTER:
                        reg = _read_regard(conn_p1, target_cid, pid)
                        op_now, tr_now = reg["opinion"], reg["trust"]
                        deeds_after = _deed_count(conn_p1)
                        eff_ok = op_now == -25 and tr_now == -15 and deeds_after > deeds_before
                        eff_detail = f"op={op_now}, tr={tr_now}, deeds={deeds_before}->{deeds_after}"
                elif pur_id == "feast":
                    _, t_gold_now = _title_gold_of(conn_p1, pid)
                    gold_ok = t_gold_now == 880
                    if is_pos:
                        exp_l = span_tables.scaled(4, band, 7)
                        exp_s = 50 + span_tables.scaled(-6, band, 7)
                        l_ops = [_read_regard(conn_p1, lc, pid)["opinion"] for lc in league_p1 if lc != pid]
                        s_now = _char_stat(conn_p1, pid, "stress")
                        eff_ok = gold_ok and bool(l_ops) and all(v == exp_l for v in l_ops) and s_now == exp_s
                        eff_detail = f"title_gold={t_gold_now}, l_ops={l_ops} (exp {exp_l}), stress={s_now} (exp {exp_s})"
                    elif band == span_tables.BAND_FAILURE:
                        exp_l = span_tables.scaled(1, band, 7)
                        l_ops = [_read_regard(conn_p1, lc, pid)["opinion"] for lc in league_p1 if lc != pid]
                        eff_ok = gold_ok and bool(l_ops) and all(v == exp_l for v in l_ops)
                        eff_detail = f"title_gold={t_gold_now}, l_ops={l_ops} (exp {exp_l})"
                    elif band == span_tables.BAND_DISASTER:
                        deeds_after = _deed_count(conn_p1)
                        line_str = str(rec.get("line") or "")
                        eff_ok = gold_ok and deeds_after > deeds_before and "{" not in line_str and bool(line_str)
                        eff_detail = f"title_gold={t_gold_now}, deeds={deeds_before}->{deeds_after}, line={line_str!r}"
                elif pur_id == "family":
                    if is_pos:
                        exp_k = span_tables.scaled(6, band, 7)
                        k_ops = [_read_regard(conn_p1, kc, pid)["opinion"] for kc in kin_ids_p1]
                        kin_ok = bool(k_ops) and all(v == exp_k for v in k_ops)
                        if band == span_tables.BAND_TRIUMPH:
                            ch_totals = [
                                sum(_char_stat(conn_p1, ch_id, sk) for sk in _skills_p3.SKILLS)
                                for ch_id in children_p1
                            ]
                            eff_ok = kin_ok and any(tot == 26 for tot in ch_totals)
                            eff_detail = f"k_ops={k_ops} (exp {exp_k}), child_skill_totals={ch_totals}"
                        else:
                            eff_ok = kin_ok
                            eff_detail = f"k_ops={k_ops} (exp {exp_k})"
                    else:
                        k_ops = [_read_regard(conn_p1, kc, pid)["opinion"] for kc in kin_ids_p1]
                        eff_ok = all(v == 0 for v in k_ops)
                        eff_detail = f"k_ops={k_ops}"
                elif pur_id == "hold_court":
                    fst_after = _fe_p3._load_state(conn_p1)
                    u_now = float((fst_after.get("unrest") or {}).get(county_id_p1, 20.0))
                    if is_pos:
                        exp_u = 20.0 + float(span_tables.scaled(-3, band, 7))
                        exp_v = span_tables.scaled(4, band, 7)
                        v_ops = [_read_regard(conn_p1, vc, pid)["opinion"] for vc in vassals_p1]
                        docket_rem = _je_p3.moot_docket(conn_p1, county_id_p1, before_minute=now_min_p1) if county_id_p1 else []
                        eff_ok = u_now == exp_u and bool(v_ops) and all(v == exp_v for v in v_ops) and len(docket_rem) == 0
                        eff_detail = f"unrest={u_now}/{exp_u}, v_ops={v_ops}/{exp_v}, docket_rem={len(docket_rem)}"
                    else:
                        eff_ok = u_now == 20.0
                        eff_detail = f"unrest={u_now}"
                elif pur_id == "oversee_works":
                    w_after = _fw_p3.works_of(_fw_p3._county_blob(conn_p1, county_id_p1)).get("active") or {}
                    m_left = int(w_after.get("months_left", 2))
                    w_done = int(w_after.get("weeks_done", 0))
                    # M1 Span overhaul a59560ac (2026-12-07): both BAND_SUCCESS and BAND_MIXED
                    # enter spec["success"] and advance work_weeks by max(1, scaled(...)) = 1
                    # (span_pursuits.py:2001-2005); only BAND_FAILURE leaves weeks_done at 0.
                    if band == span_tables.BAND_TRIUMPH:
                        eff_ok = m_left == 1 and w_done == 4
                    elif band in (span_tables.BAND_SUCCESS, span_tables.BAND_MIXED):
                        eff_ok = m_left == 2 and w_done == 1
                    else:
                        eff_ok = m_left == 2 and w_done == 0
                    eff_detail = f"months_left={m_left}, weeks_done={w_done}"
                elif pur_id == "drill":
                    du_after = (_fe_p3._load_state(conn_p1).get("drill_until") or {})
                    if is_pos:
                        eff_ok = int(du_after.get(lord_tid_p1, 0)) == start_day_p1 + 7 + 90
                    else:
                        eff_ok = not du_after
                    eff_detail = f"drill_until={du_after}"
                elif pur_id == "hunt":
                    s_now = _char_stat(conn_p1, pid, "stress")
                    if is_pos:
                        exp_s = 50 + span_tables.scaled(-8, band, 7)
                        exp_c = span_tables.scaled(4, band, 7)
                        comps = rec.get("companions") or []
                        c_ops = [_read_regard(conn_p1, cc, pid)["opinion"] for cc in comps]
                        eff_ok = s_now == exp_s and bool(comps) and all(v == exp_c for v in c_ops)
                        eff_detail = f"stress={s_now}/{exp_s}, comps={comps}, c_ops={c_ops}/{exp_c}"
                    elif band == span_tables.BAND_FAILURE:
                        eff_ok = s_now == 50
                        eff_detail = f"stress={s_now}"
                    elif band == span_tables.BAND_DISASTER:
                        active_tt = _tte_p3.get_active_temp_traits(conn_p1, pid, now_min_p1)
                        eff_ok = any(t.get("trait") == "Wounded" for t in active_tt)
                        eff_detail = f"temp_traits={active_tt}"
                elif pur_id == "train":
                    m_now = _char_stat(conn_p1, pid, "martial")
                    s_now = _char_stat(conn_p1, pid, "stress")
                    if is_pos:
                        exp_s = 50 + span_tables.scaled(2, band, 7)
                        eff_ok = m_now == 6 and s_now == exp_s
                        eff_detail = f"martial={m_now}/6, stress={s_now}/{exp_s}"
                    elif band == span_tables.BAND_FAILURE:
                        exp_s = 50 + span_tables.scaled(2, band, 7)
                        eff_ok = m_now == 5 and s_now == exp_s
                        eff_detail = f"martial={m_now}/5, stress={s_now}/{exp_s}"
                    elif band == span_tables.BAND_DISASTER:
                        active_tt = _tte_p3.get_active_temp_traits(conn_p1, pid, now_min_p1)
                        eff_ok = any(t.get("trait") == "Wounded" for t in active_tt)
                        eff_detail = f"temp_traits={active_tt}"
                elif pur_id == "study":
                    l_now = _char_stat(conn_p1, pid, "learning")
                    st_now = _char_stat(conn_p1, pid, "stewardship")
                    s_now = _char_stat(conn_p1, pid, "stress")
                    if is_pos:
                        exp_s = 50 + span_tables.scaled(-2, band, 7)
                        eff_ok = (l_now + st_now) == 11 and s_now == exp_s
                        eff_detail = f"learning={l_now}, stewardship={st_now}, stress={s_now}/{exp_s}"
                    else:
                        eff_ok = l_now == 5 and st_now == 5 and s_now == 50
                        eff_detail = f"learning={l_now}, stewardship={st_now}, stress={s_now}"
                elif pur_id == "devotion":
                    p_now = _char_stat(conn_p1, pid, "piety")
                    s_now = _char_stat(conn_p1, pid, "stress")
                    if is_pos:
                        exp_p = 20 + span_tables.scaled(4, band, 7)
                        exp_s = 50 + span_tables.scaled(-6, band, 7)
                        ch_ok = True
                        if chaplain_p1:
                            ch_ok = _read_regard(conn_p1, chaplain_p1, pid)["opinion"] == span_tables.scaled(3, band, 7)
                        eff_ok = p_now == exp_p and s_now == exp_s and ch_ok
                        eff_detail = f"piety={p_now}/{exp_p}, stress={s_now}/{exp_s}, ch_ok={ch_ok}"
                    else:
                        exp_p = 20 + span_tables.scaled(1, band, 7)
                        eff_ok = p_now == exp_p
                        eff_detail = f"piety={p_now}/{exp_p}"
                elif pur_id == "rest":
                    s_now = _char_stat(conn_p1, pid, "stress")
                    h_now = _char_stat(conn_p1, pid, "health")
                    if is_pos:
                        exp_s = 50 + span_tables.scaled(-8, band, 7)
                        exp_h = 60 + span_tables.scaled(3, band, 7)
                        eff_ok = s_now == exp_s and h_now == exp_h
                        eff_detail = f"stress={s_now}/{exp_s}, health={h_now}/{exp_h}"
                    else:
                        eff_ok = s_now == 50 and h_now == 60
                        eff_detail = f"stress={s_now}, health={h_now}"
                elif pur_id == "work_trade":
                    s_now = _char_stat(conn_p1, pid, "stress")
                    g_now = _char_stat(conn_p1, pid, "gold")
                    exp_s = 50 + span_tables.scaled(1 if is_pos else 2, band, 7)
                    earned = int((rec.get("effects") or {}).get("earned_pence") or 0)
                    eff_ok = s_now == exp_s and g_now == 1000 + earned
                    eff_detail = f"stress={s_now}/{exp_s}, gold={g_now}/{1000 + earned}"

            check(
                f"p.1 lord {pur_id} [{band}] resolves cleanly with expected graph effect",
                no_exc and no_skip_log and band_ok and eff_ok,
                f"exc={exc}, skip_in_out={not no_skip_log}, band={rec.get('band') if isinstance(rec, dict) else None}, {eff_detail}, out={cap_out!r}",
            )

    # -------------------------------------------------------------------------
    # (p.2) Every NPC pursuit in span_tables.NPC_PURSUITS (+ flirt_at_lord)
    # -------------------------------------------------------------------------
    conn_p2 = reset_copy("p2_npc_pursuits")
    _skills_p3.ensure_schema(conn_p2)
    _fe_p3.ensure_schema(conn_p2)
    _je_p3.ensure_schema(conn_p2)
    _deeds_mod.ensure_schema(conn_p2)

    d_p2, t_p2 = span_engine._clock(conn_p2)
    start_day_p2 = d_p2.toordinal()
    now_min_p2 = (start_day_p2 + 7) * 1440 + 12 * 60
    league_p2 = span_engine._league_cids(conn_p2, pid, start_day_p2 * 1440 + int(t_p2))
    fort_souls_p2 = [c for c in span_pursuits._fort_souls(conn_p2, fort_id) if c != pid]
    if not league_p2:
        league_p2 = fort_souls_p2[:6]

    # Pick an adult unwed NPC actor and an adult unwed NPC target for romance/social
    adult_npcs_p2 = [
        c for c in (league_p2 + fort_souls_p2)
        if c != pid and not span_pursuits._fenced_age(conn_p2, c)
    ]
    npc_actor_p2 = adult_npcs_p2[0] if adult_npcs_p2 else league_p2[0]
    npc_target_p2 = next((c for c in adult_npcs_p2 if c != npc_actor_p2), fort_souls_p2[-1])

    # Ensure npc_actor_p2 and npc_target_p2 are unwed and not kin/lovers so flirt/court are unblocked
    for rel_t in ("MARRIED_TO", "BETROTHED_TO", "IS_LOVER", "IS_PARENT_OF", "IS_CHILD_OF"):
        # Kuzu refuses an undirected DELETE: both directions, one at a time.
        for _q in (f"MATCH (a:Character)-[r:{rel_t}]->(b:Character) WHERE a.id IN $ids DELETE r",
                   f"MATCH (b:Character)-[r:{rel_t}]->(a:Character) WHERE a.id IN $ids DELETE r"):
            conn_p2.execute(_q, {"ids": [npc_actor_p2, npc_target_p2, pid]})
    _de_p3._ensure_flag_edge(conn_p2, npc_actor_p2, npc_target_p2, "HAS_MET")
    _de_p3._ensure_flag_edge(conn_p2, npc_target_p2, npc_actor_p2, "HAS_MET")

    # Find or configure an officer NPC for `petition`
    officer_npc_p2 = npc_actor_p2
    officer_role_p2 = "steward"
    for cand_c in league_p2 + fort_souls_p2:
        cinfo = span_pursuits._char_info(conn_p2, cand_c)
        rk = _hg_p3.role_key_of(cinfo["roles"]) if cinfo else None
        if rk in ("steward", "marshal", "chancellor", "spymaster", "chaplain"):
            officer_npc_p2 = cand_c
            officer_role_p2 = rk
            break
    lord_tid_p2, _ = _title_gold_of(conn_p2, pid)
    fst_p2 = _fe_p3._load_state(conn_p2)
    fst_p2.setdefault("officer_goals", {}).setdefault(lord_tid_p2, {})[officer_role_p2] = {
        "kind": "raise_retinue",
        "ask": "raising more men for the retinue",
    }
    _fe_p3._save_state(conn_p2, fst_p2)

    chaplain_p2 = None
    for fcid in fort_souls_p2:
        cinfo = span_pursuits._char_info(conn_p2, fcid)
        if cinfo and ({"chaplain", "priest"} & {str(r).lower() for r in cinfo["roles"]}):
            chaplain_p2 = fcid
            break

    targeted_npc_pursuits = {
        "befriend",
        "win_favour",
        "flirt",
        "flirt_at_lord",
        "court",
        "undermine",
        "scheme",
        "proselytise",      # CONVERSION V4b: preaching has a soul to preach to (span_tables 'target' memory)
    }
    npc_pursuit_cases = list(span_tables.NPC_PURSUITS) + ["flirt_at_lord"]
    for pur_case in npc_pursuit_cases:
        actual_key = "flirt_at_lord" if pur_case == "flirt_at_lord" else pur_case
        raw_pur = "flirt" if pur_case == "flirt_at_lord" else pur_case
        spec = span_tables.PURSUITS[actual_key]
        if actual_key == "scheme":
            valid_bands = [span_tables.BAND_SUCCESS]
        else:
            valid_bands = [
                b for b in span_tables.BANDS
                if b != span_tables.BAND_DISASTER or spec.get("risky")
            ]

        actor_c = officer_npc_p2 if actual_key == "petition" else npc_actor_p2
        if actual_key == "flirt_at_lord":
            target_c = pid
        elif actual_key in targeted_npc_pursuits:
            target_c = npc_target_p2 if npc_target_p2 != actor_c else npc_actor_p2
        else:
            target_c = None

        for band in valid_bands:
            # bf1104c W4: the Chronicle line is now written only when the petition STORE opened the
            # petition (a second from the same soul, or one from a soul already of the household,
            # is refused). This case tests the beat's effect, not the store's gates (matter_fixes_probe
            # holds those): start each band with an empty store and let the actor ask.
            from db import matters as _mt_p2, petitions as _pt_p2
            _ms_p2 = _mt_p2.load_matters_state(conn_p2)
            _ms_p2["petitions"] = []
            _ms_p2["petition_rest"] = {}
            _mt_p2.save_matters_state(conn_p2, _ms_p2)
            _pt_p2._real_aoh = getattr(_pt_p2, "_real_aoh", _pt_p2._already_of_household)
            _pt_p2._already_of_household = lambda *a, **k: False
            for fcid in set(fort_souls_p2) | {pid, actor_c, npc_target_p2}:
                _zero_pair_regard(conn_p2, fcid, actor_c)
                _zero_pair_regard(conn_p2, actor_c, fcid)
                if target_c:
                    _zero_pair_regard(conn_p2, fcid, target_c)

            _set_char_stat(conn_p2, actor_c, "stress", 50)
            _set_char_stat(conn_p2, actor_c, "piety", 20)
            _set_char_stat(conn_p2, actor_c, "health", 60)
            _set_char_stat(conn_p2, actor_c, "gold", 1000)
            for sk_col in _skills_p3.SKILLS:
                _set_char_stat(conn_p2, actor_c, sk_col, 5)
            if target_c:
                _set_char_stat(conn_p2, target_c, "gold", 500)
            _tte_p3.remove_temp_trait(conn_p2, actor_c, "Wounded")

            if actual_key == "court":
                conn_p2.execute(
                    "MATCH (e:EventNode) WHERE e.type = 'romance_arc' DETACH DELETE e"
                )
            elif actual_key == "scheme":
                from db import plots as _plots_p3
                _plots_p3.ensure_schema(conn_p2)
                conn_p2.execute(
                    "MATCH (e:EventNode) WHERE e.type = 'drama_thread' DETACH DELETE e"
                )
                conn_p2.execute(
                    "MATCH (p:PlotNode) DETACH DELETE p"
                )
                _de_p3._ensure_flag_edge(conn_p2, actor_c, target_c, "IS_RIVAL")

            deeds_before = _deed_count(conn_p2)
            pick_arg = {"pursuit": raw_pur, "target": target_c or ""}
            span_obj = {
                "id": f"spn_p2_{pur_case}_{band}",
                "pid": pid,
                "lord_id": pid,
                "fort_id": fort_id,
                "league": list(league_p2),
                "start_day": start_day_p2,
                "start_min": int(t_p2),
                "days": 7,
                "done": 7,
                "slots": [],
                "npc_picks": {actor_c: pick_arg},
                "edge_totals": {},
                "skill_gains": {},
                "beat_log": [],
                "petitions": [],
                "flirt_triumphs": [],
                "home_deeds_count": 0,
                "home_deed_lines": [],
                "wakes": dict(all_wakes_off),
                "headlines": [],
                "wake": None,
                "status": "open",
                "prisoner": False,
            }
            rec, exc, cap_out = _call_resolve_beat_forced(
                conn_p2,
                span_obj,
                actor_c,
                pick_arg,
                7,
                band,
                pursuit=raw_pur,
                target=target_c,
            )

            no_exc = exc is None and isinstance(rec, dict) and not rec.get("skipped")
            no_skip_log = "skipped:" not in cap_out
            band_ok = isinstance(rec, dict) and rec.get("band") == band
            is_pos = band in (
                span_tables.BAND_TRIUMPH,
                span_tables.BAND_SUCCESS,
                span_tables.BAND_MIXED,
            )

            eff_ok = False
            eff_detail = ""
            if no_exc:
                if actual_key == "befriend":
                    op_now = _read_regard(conn_p2, target_c, actor_c)["opinion"]
                    exp_op = span_tables.scaled(6 if is_pos else -2, band, 7)
                    # two NPCs: the actor's opinion of the target moves at HALF (user 11-04)
                    rev_op = _read_regard(conn_p2, actor_c, target_c)["opinion"]
                    exp_rev = _half_away(exp_op)
                    eff_ok = op_now == exp_op and rev_op == exp_rev
                    eff_detail = f"op={op_now}/{exp_op}, reciprocal={rev_op}/{exp_rev}"
                elif actual_key == "win_favour":
                    act_g = _char_stat(conn_p2, actor_c, "gold")
                    targ_g = _char_stat(conn_p2, target_c, "gold")
                    op_now = _read_regard(conn_p2, target_c, actor_c)["opinion"]
                    gold_ok = act_g == 990 and targ_g == 510
                    exp_op = span_tables.scaled(8, band, 7) if is_pos else 0
                    rev_op = _read_regard(conn_p2, actor_c, target_c)["opinion"]
                    exp_rev = _half_away(exp_op)
                    eff_ok = gold_ok and op_now == exp_op and rev_op == exp_rev
                    eff_detail = (f"act_g={act_g}, targ_g={targ_g}, op={op_now}/{exp_op}, "
                                  f"reciprocal={rev_op}/{exp_rev}")
                elif actual_key == "flirt":
                    at_now = _read_regard(conn_p2, target_c, actor_c)["attraction"]
                    exp_at = span_tables.scaled(6 if is_pos else -4, band, 7)
                    rev_at = _read_regard(conn_p2, actor_c, target_c)["attraction"]
                    exp_rev = _half_away(exp_at)
                    eff_ok = at_now == exp_at and rev_at == exp_rev
                    eff_detail = f"attraction={at_now}/{exp_at}, reciprocal={rev_at}/{exp_rev}"
                elif actual_key == "flirt_at_lord":
                    reg = _read_regard(conn_p2, actor_c, pid)
                    at_now, op_now = reg["attraction"], reg["opinion"]
                    # aimed at the LORD (user 11-04): the dice move NO regard either way - the lord's
                    # answer does (span_toward_answer_probe). The triumph's queued approach stays.
                    lord_back = _read_regard(conn_p2, pid, actor_c)
                    q_ok = (band != span_tables.BAND_TRIUMPH) or (actor_c in span_obj.get("flirt_triumphs", []))
                    eff_ok = at_now == 0 and op_now == 0 and not any(lord_back.values()) and q_ok
                    eff_detail = f"at={at_now}, op={op_now}, lord_back={lord_back}, q_ok={q_ok}"
                elif actual_key == "court":
                    arc = _re_p3.arc_for_pair(conn_p2, actor_c, target_c)
                    dates_n = int((arc or {}).get("detail", {}).get("dates") or 0) if arc else 0
                    if is_pos:
                        eff_ok = dates_n >= 1
                    else:
                        eff_ok = dates_n == 0
                    eff_detail = f"arc_dates={dates_n}"
                elif actual_key == "undermine":
                    if is_pos:
                        exp_op = span_tables.scaled(-5, band, 7)
                        acqs = (rec.get("effects") or {}).get("acquaintances") or []
                        acq_ops = [_read_regard(conn_p2, a, target_c)["opinion"] for a in acqs]
                        eff_ok = 1 <= len(acqs) <= 3 and all(v == exp_op for v in acq_ops)
                        eff_detail = f"acqs={acqs}, acq_ops={acq_ops}/{exp_op}"
                    elif band == span_tables.BAND_FAILURE:
                        eff_ok = _read_regard(conn_p2, target_c, actor_c)["opinion"] == 0
                        eff_detail = "failure no-op"
                    elif band == span_tables.BAND_DISASTER:
                        reg = _read_regard(conn_p2, target_c, actor_c)
                        op_now, tr_now = reg["opinion"], reg["trust"]
                        deeds_after = _deed_count(conn_p2)
                        eff_ok = op_now == -25 and tr_now == -15 and deeds_after > deeds_before
                        eff_detail = f"op={op_now}, tr={tr_now}, deeds={deeds_before}->{deeds_after}"
                elif actual_key == "train":
                    m_now = _char_stat(conn_p2, actor_c, "martial")
                    s_now = _char_stat(conn_p2, actor_c, "stress")
                    if is_pos:
                        eff_ok = m_now == 6 and s_now == 50 + span_tables.scaled(2, band, 7)
                    elif band == span_tables.BAND_FAILURE:
                        eff_ok = m_now == 5 and s_now == 50 + span_tables.scaled(2, band, 7)
                    elif band == span_tables.BAND_DISASTER:
                        active_tt = _tte_p3.get_active_temp_traits(conn_p2, actor_c, now_min_p2)
                        eff_ok = any(t.get("trait") == "Wounded" for t in active_tt)
                    eff_detail = f"martial={m_now}, stress={s_now}"
                elif actual_key == "study":
                    l_now = _char_stat(conn_p2, actor_c, "learning")
                    st_now = _char_stat(conn_p2, actor_c, "stewardship")
                    s_now = _char_stat(conn_p2, actor_c, "stress")
                    if is_pos:
                        eff_ok = (l_now + st_now) == 11 and s_now == 50 + span_tables.scaled(-2, band, 7)
                    else:
                        eff_ok = l_now == 5 and st_now == 5 and s_now == 50
                    eff_detail = f"learning={l_now}, stewardship={st_now}, stress={s_now}"
                elif actual_key == "devotion":
                    p_now = _char_stat(conn_p2, actor_c, "piety")
                    if is_pos:
                        exp_p = 20 + span_tables.scaled(4, band, 7)
                        ch_ok = True
                        if chaplain_p2 and chaplain_p2 != actor_c:
                            ch_ok = _read_regard(conn_p2, chaplain_p2, actor_c)["opinion"] == span_tables.scaled(3, band, 7)
                        eff_ok = p_now == exp_p and ch_ok
                    else:
                        eff_ok = p_now == 20 + span_tables.scaled(1, band, 7)
                    eff_detail = f"piety={p_now}"
                elif actual_key == "rest":
                    s_now = _char_stat(conn_p2, actor_c, "stress")
                    h_now = _char_stat(conn_p2, actor_c, "health")
                    if is_pos:
                        eff_ok = s_now == 50 + span_tables.scaled(-8, band, 7) and h_now == 60 + span_tables.scaled(3, band, 7)
                    else:
                        eff_ok = s_now == 50 and h_now == 60
                    eff_detail = f"stress={s_now}, health={h_now}"
                elif actual_key == "work_trade":
                    s_now = _char_stat(conn_p2, actor_c, "stress")
                    g_now = _char_stat(conn_p2, actor_c, "gold")
                    exp_s = 50 + span_tables.scaled(1 if is_pos else 2, band, 7)
                    earned = int((rec.get("effects") or {}).get("earned_pence") or 0)
                    eff_ok = s_now == exp_s and g_now == 1000 + earned
                    eff_detail = f"stress={s_now}/{exp_s}, gold={g_now}/{1000 + earned}"
                elif actual_key in ("seek_advancement", "petition"):
                    op_now = _read_regard(conn_p2, actor_c, pid)["opinion"]
                    pets = span_obj.get("petitions") or []
                    if is_pos:
                        exp_op = span_tables.scaled(2, band, 7)
                        eff_ok = op_now == exp_op and any(p.get("cid") == actor_c and p.get("ask") for p in pets)
                    else:
                        eff_ok = op_now == 0 and len(pets) == 0
                    eff_detail = f"op={op_now}, petitions={pets}"
                elif actual_key == "proselytise":
                    # CONVERSION V4b: success = piety +2 (scaled) and the V3 ask is MADE (preach_asked is
                    # set either way: the asked soul may refuse or not be ask-able - its own turn);
                    # failure = nothing (span_tables: failure=dict())
                    p_now = _char_stat(conn_p2, actor_c, "piety")
                    effs = rec.get("effects") or {}
                    if is_pos:
                        eff_ok = p_now == 20 + span_tables.scaled(2, band, 7) and "preach_asked" in effs
                    else:
                        eff_ok = p_now == 20 and "preach_asked" not in effs
                    eff_detail = f"piety={p_now}, effects={effs}"
                elif actual_key == "scheme":
                    threads_now = _de_p3._load_threads(conn_p2, fort_id)
                    eff_ok = bool((rec.get("effects") or {}).get("thread_opened")) and len(threads_now) >= 1
                    eff_detail = f"effects={rec.get('effects')}, threads_count={len(threads_now)}"

            check(
                f"p.2 npc {pur_case} [{band}] resolves cleanly with expected graph effect",
                no_exc and no_skip_log and band_ok and eff_ok,
                f"exc={exc}, skip_in_out={not no_skip_log}, band={rec.get('band') if isinstance(rec, dict) else None}, {eff_detail}, out={cap_out!r}",
            )

    try:
        from db import petitions as _pt_p2b
        _pt_p2b._already_of_household = getattr(_pt_p2b, "_real_aoh", _pt_p2b._already_of_household)
    except Exception:
        pass

    # -------------------------------------------------------------------------
    # (p.3) write_span_memories after a span with feast + befriend writes at
    # least one MemoryNode for a league soul, with {season}/{year} filled
    # -------------------------------------------------------------------------
    conn_p3 = reset_copy("p3_memories")
    d_p3, t_p3 = span_engine._clock(conn_p3)
    start_day_p3 = d_p3.toordinal()
    now_min_p3 = (start_day_p3 + 7) * 1440 + int(t_p3)
    league_p3 = span_engine._league_cids(conn_p3, pid, start_day_p3 * 1440 + int(t_p3))
    fort_souls_p3 = [c for c in span_pursuits._fort_souls(conn_p3, fort_id) if c != pid]
    if not league_p3:
        league_p3 = fort_souls_p3[:6]
    bef_target_p3 = league_p3[0]

    mem_before_p3 = {
        (str(r[0]), str(r[1]))
        for r in _rows(
            conn_p3,
            "MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE c.id IN $ids RETURN c.id, m.id ORDER BY c.id, m.id",
            {"ids": list(league_p3)},
        )
    }

    span_mem_obj = {
        "id": "spn_p3_mem",
        "pid": pid,
        "lord_id": pid,
        "fort_id": fort_id,
        "league": list(league_p3),
        "start_day": start_day_p3,
        "start_min": int(t_p3),
        "days": 7,
        "done": 7,
        "slots": [
            {"slot": 0, "pursuit": "feast", "target": ""},
            {"slot": 1, "pursuit": "befriend", "target": bef_target_p3},
        ],
        "beat_log": [],
    }
    _call_resolve_beat_forced(
        conn_p3,
        span_mem_obj,
        pid,
        0,
        7,
        span_tables.BAND_SUCCESS,
        pursuit="feast",
        target=None,
    )
    _call_resolve_beat_forced(
        conn_p3,
        span_mem_obj,
        pid,
        1,
        7,
        span_tables.BAND_SUCCESS,
        pursuit="befriend",
        target=bef_target_p3,
    )

    buf_p3 = io.StringIO()
    with contextlib.redirect_stdout(buf_p3):
        written_cnt = span_pursuits.write_span_memories(
            conn_p3, pid, span_mem_obj, now_min_p3
        )
    out_p3 = buf_p3.getvalue()
    if out_p3:
        sys.stdout.write(out_p3)
        sys.stdout.flush()

    mem_rows_p3 = [
        (str(r[0]), str(r[1]), str(r[2] or ""))
        for r in _rows(
            conn_p3,
            "MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE c.id IN $ids RETURN c.id, m.id, m.subjective_summary ORDER BY c.id, m.id",
            {"ids": list(league_p3)},
        )
        if (str(r[0]), str(r[1])) not in mem_before_p3
    ]
    summaries_p3 = [r[2] for r in mem_rows_p3]
    check(
        "p.3 write_span_memories after feast + befriend writes >=1 league MemoryNode with {season}/{year} filled",
        written_cnt >= 1
        and len(mem_rows_p3) >= 1
        and all("{" not in s and "}" not in s and len(s) > 10 for s in summaries_p3)
        and "skipped:" not in out_p3,
        f"written_cnt={written_cnt}, mem_rows={mem_rows_p3}, out={out_p3!r}",
    )

    # -------------------------------------------------------------------------
    # (p.4) chronicle_paragraph with stub client returning JSON paragraph vs raising
    # -------------------------------------------------------------------------
    class _StubOKClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(
                                    content='{"paragraph": "The days were quiet."}'
                                )
                            )
                        ]
                    )

    class _StubRaiseClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    raise RuntimeError("stub LLM connection refused")

    para_ok = span_pursuits.chronicle_paragraph(
        _StubOKClient(),
        {"pursuits": ["You spent time with your household."], "house": [], "realm": [], "world": []},
        lord_style="Lord William",
        fort_name="the keep",
        dates_str="14 October – 21 October 1066",
        season_str="autumn",
    )
    check(
        "p.4a chronicle_paragraph with stub client returns 'The days were quiet.'",
        para_ok == "The days were quiet.",
        f"para_ok={para_ok!r}",
    )

    exc_p4b = None
    para_err = None
    try:
        buf_p4b = io.StringIO()
        with contextlib.redirect_stdout(buf_p4b):
            para_err = span_pursuits.chronicle_paragraph(
                _StubRaiseClient(),
                {"pursuits": ["You spent time with your household."], "house": [], "realm": [], "world": []},
                lord_style="Lord William",
                fort_name="the keep",
                dates_str="14 October – 21 October 1066",
                season_str="autumn",
            )
    except Exception as exc:
        print(f"[span_probe] chronicle_paragraph raising stub skipped: {exc}")
        exc_caught_p4b = exc
        exc_p4b = exc_caught_p4b
    check(
        "p.4b chronicle_paragraph with raising stub returns empty string and does not raise",
        exc_p4b is None and para_err == "",
        f"exc={exc_p4b}, para_err={para_err!r}",
    )

    # -------------------------------------------------------------------------
    # (p.5) Lord dying mid-span (death_engine.kill on day 2) ends span with
    # lord_dead wake and no further step runs
    # -------------------------------------------------------------------------
    conn_p5 = reset_copy("p5_lord_dead")
    beg_p5 = span_engine.begin(conn_p5, pid, 7, [], all_wakes_off)
    check("p.5a begin 7-day span for lord_dead test", bool(beg_p5.get("ok")), str(beg_p5))

    step1_p5 = span_engine.step(conn_p5, pid)
    check(
        "p.5b day 1 step advances normally before lord dies",
        bool(step1_p5.get("ok")) and not step1_p5.get("done"),
        str(step1_p5),
    )

    # Kill the lord on day 2 via death_engine.kill
    d_kill, t_kill = span_engine._clock(conn_p5)
    kill_min = d_kill.toordinal() * 1440 + int(t_kill)
    death_engine.kill(conn_p5, pid, "illness", at_minute=kill_min)

    step2_p5 = span_engine.step(conn_p5, pid)
    wake_p5 = step2_p5.get("wake") or {}
    day_after_dead = step2_p5.get("day")
    step3_p5 = span_engine.step(conn_p5, pid)
    d_final, _ = span_engine._clock(conn_p5)
    check(
        "p.5c lord dying on day 2 ends span with lord_dead wake and no further step runs",
        # the heir's succession closes a dead lord's open span itself (heir_session, 8ac73175 /
        # Argon R1: restored on the heir it would reopen with 'You have died'): then the next step
        # finds no open span - the span is still over and the clock did not run on
        (wake_p5.get("kind") == "lord_dead" or step2_p5.get("reason") == "no open span")
        and bool(step2_p5.get("done"))
        and not bool(step3_p5.get("ok"))
        and d_final.toordinal() == day_after_dead,
        f"step2={step2_p5}, step3={step3_p5}, final_day={d_final.toordinal()}",
    )

    # -------------------------------------------------------------------------
    # (p.6) Commodities Wave 2 C2:
    #   (1) _while_away_ledger reports lord's carts and cog (runs, earned, losses)
    #   (2) A held county crossing into Famine during a span returns a famine wake
    #   (3) Pre-existing famine county does not trigger famine wake
    # -------------------------------------------------------------------------
    conn_p6 = reset_copy("p6_commodities_c2")
    from db import econ, econ_catalog as ec

    top_tid, held_titles = span_engine._lord_title_ids(conn_p6, pid)
    all_titles = set(held_titles or ())
    if top_tid:
        all_titles.add(top_tid)
    test_title = sorted(all_titles)[0] if all_titles else "t_test_title"

    # Setup econ_state with carts and a cog
    econ_st = econ.load(conn_p6)
    econ_st["carts"] = {
        "cart_p6_1": {
            "owner_title": test_title,
            "owner_cid": pid,
            "carter": "ch_carter1",
            "runs": 3,
            "earned_d": 240,
            "lost_day": 0,
        },
        "cart_p6_2": {
            "owner_title": test_title,
            "owner_cid": pid,
            "carter": "ch_carter2",
            "runs": 1,
            "earned_d": 60,
            "lost_day": 100,
        },
    }
    econ_st["cogs"] = {
        "cog_p6_1": {
            "owner_title": test_title,
            "owner_cid": pid,
            "master": "ch_master1",
            "runs": 2,
            "earned_d": 500,
            "lost_day": 0,
        },
    }
    econ.save(conn_p6, econ_st)

    # Seed a sponsored cart run and a sponsored merchant train in journeys.
    # The cart run carries cargo["cart_id"] and must be skipped when collecting
    # trains so it is not double-counted (once as cart, once as train).
    test_journeys = [
        {
            "kind": "merchant_run",
            "trip_id": "trip_cart_p6",
            "cargo": {
                "sponsor_cid": pid,
                "cart_id": "cart_p6_1",
                "good": "grain_sack",
                "lots": 1,
            },
            "itinerary": ["l_a", "l_b"],
        },
        {
            "kind": "merchant_run",
            "trip_id": "trip_train_p6",
            "cargo": {
                "sponsor_cid": pid,
                "good": "wool",
                "lots": 4,
            },
            "itinerary": ["l_c", "l_d"],
        },
    ]
    conn_p6.execute(
        "MATCH (g:GameState) SET g.journeys = $j",
        {"j": json.dumps(test_journeys)},
    )

    d_p6, t_p6 = span_engine._clock(conn_p6)
    day_ord_p6 = d_p6.toordinal()
    ledger_p6 = span_engine._while_away_ledger(conn_p6, pid, day_ord_p6, day_ord_p6 * 1440 + int(t_p6))

    check(
        "p.6a _while_away_ledger lists carts with runs, earned_d and losses",
        len(ledger_p6.get("carts") or []) == 1
        and ledger_p6["carts"][0]["runs"] == 4
        and ledger_p6["carts"][0]["earned_d"] == 300
        and ledger_p6["carts"][0]["losses"] == 1
        and any("cart" in ln.lower() and "4 runs" in ln.lower() and "300d earned" in ln.lower() for ln in (ledger_p6.get("lines") or [])),
        f"carts={ledger_p6.get('carts')}, lines={ledger_p6.get('lines')}",
    )
    check(
        "p.6a2 _while_away_ledger skips merchant_run rows with cart_id from trains",
        len(ledger_p6.get("trains") or []) == 1
        and ledger_p6["trains"][0]["trip_id"] == "trip_train_p6"
        and ledger_p6["trains"][0]["good"] == "wool",
        f"trains={ledger_p6.get('trains')}",
    )
    conn_p6.execute("MATCH (g:GameState) SET g.journeys = '[]'")
    check(
        "p.6b _while_away_ledger lists cog with runs, earned_d and losses",
        len(ledger_p6.get("cogs") or []) == 1
        and ledger_p6["cogs"][0]["runs"] == 2
        and ledger_p6["cogs"][0]["earned_d"] == 500
        and ledger_p6["cogs"][0]["losses"] == 0
        and any("cog" in ln.lower() and "2 runs" in ln.lower() and "500d earned" in ln.lower() for ln in (ledger_p6.get("lines") or [])),
        f"cogs={ledger_p6.get('cogs')}, lines={ledger_p6.get('lines')}",
    )

    # Find a county held by the lord
    held_cid = None
    for _tid, cid, _cname in _rows(
            conn_p6,
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "WHERE l.type = 'County' "
            "RETURN t.id, l.id, l.name ORDER BY l.id",
            {"p": pid}):
        held_cid = cid
        break

    if held_cid:
        # Ensure county is NOT famine at start
        econ_st = econ.load(conn_p6)
        econ.county(econ_st, held_cid)["band"] = ec.BAND_ENOUGH
        econ.save(conn_p6, econ_st)

        # Famine the only wake on (like c's letter-only span): with every wake on, a council
        # sitting due on the first day lands step 1 before it (no day turned) and the
        # stewards' monthly account wakes step 2, so the famine day is not the step asked.
        # 14 days: room to reach the weekly band day on any world's start date.
        beg_fam = span_engine.begin(conn_p6, pid, 14, [],
                                    {k: (k == "famine") for k in span_engine.DEFAULT_WAKES})
        check("p.6c begin span for famine wake test ok", bool(beg_fam.get("ok")), str(beg_fam))

        step1_fam = span_engine.step(conn_p6, pid)
        # The span looks for a new famine only on its first day and on the finance sweep's
        # weekly band day (span_engine: new_day_ord % 7 == 3). Walk on to the eve of that
        # day (any world's start date), so the famine below strikes on a day it is looked for.
        _p6_pre_wakes = [step1_fam.get("wake")]
        for _ in range(6):
            if (span_engine._clock(conn_p6)[0].toordinal() + 1) % 7 == 3:
                break
            _p6_pre_wakes.append(span_engine.step(conn_p6, pid).get("wake"))
        check(
            "p.6d day 1 has no famine wake before famine strikes",
            all((w or {}).get("kind") != "famine" for w in _p6_pre_wakes),
            f"wakes={_p6_pre_wakes}",
        )

        # County crosses into Famine on day 2 - for real: its food is emptied
        # too, or a weekly step landing on this day recomputes the band from
        # the stock and the forced word is undone.
        econ_st = econ.load(conn_p6)
        _c6 = econ.county(econ_st, held_cid)
        _c6["band"] = ec.BAND_FAMINE
        for _g in ec.EAT_ORDER:
            (_c6.setdefault("stock", {}))[_g] = 0.0
        econ.save(conn_p6, econ_st)

        step2_fam = span_engine.step(conn_p6, pid)
        wake2 = step2_fam.get("wake") or {}
        check(
            "p.6e county crossing into Famine returns famine wake with may_carry_on",
            wake2.get("kind") == "famine"
            and wake2.get("ref") == held_cid
            and wake2.get("may_carry_on") is True
            and "famine" in (wake2.get("text") or "").lower(),
            f"wake2={wake2}",
        )
        check(
            "p.6f famine wake headline recorded in headlines_today",
            any("famine" in h.lower() for h in (step2_fam.get("headlines_today") or [])),
            f"headlines_today={step2_fam.get('headlines_today')}",
        )

        # carry_on clears the wake
        co_fam = span_engine.carry_on(conn_p6, pid)
        check("p.6g carry_on clears declinable famine wake", bool(co_fam.get("ok")), str(co_fam))

        # day 3 does not wake again for the same famine county
        step3_fam = span_engine.step(conn_p6, pid)
        check(
            "p.6h already-seen famine county does not wake again",
            (step3_fam.get("wake") or {}).get("kind") != "famine",
            f"step3 wake={step3_fam.get('wake')}",
        )

        # Pre-existing famine county does not wake
        conn_fam_pre = reset_copy("p6_famine_pre")
        # reset_copy closed the old connection: every later check uses this one
        conn_p6 = conn_fam_pre
        econ_st = econ.load(conn_fam_pre)
        econ.county(econ_st, held_cid)["band"] = ec.BAND_FAMINE
        econ.save(conn_fam_pre, econ_st)

        beg_fam_pre = span_engine.begin(conn_fam_pre, pid, 7, [])
        check("p.6i begin with existing famine county ok", bool(beg_fam_pre.get("ok")), str(beg_fam_pre))

        step1_pre = span_engine.step(conn_fam_pre, pid)
        check(
            "p.6j county already in famine before span does not trigger famine wake",
            (step1_pre.get("wake") or {}).get("kind") != "famine",
            f"wake={step1_pre.get('wake')}",
        )

        # (p.6k-n) Review findings (FZ5 / Argon):
        #   (1) Famine check runs only on first day and weekly step (Wednesday, d_ord % 7 == 3);
        #       a non-weekly day (e.g. Thursday) does not run the check or wake.
        #   (2) When two counties cross into famine, only the first wakes on this check
        #       and only that county is marked seen; the second wakes on the next weekly check.
        #   (3) When another wake fires first, famine counties are not marked seen.
        wed_ord = 389000
        while wed_ord % 7 != 3:
            wed_ord += 1
        thu_ord = wed_ord + 1

        mock_span_thu = {
            "wakes": {"famine": True},
            "done": 2,  # Not first day
            "start_day": wed_ord - 2,
            "seen_famine": [],
        }
        wake_thu = span_engine._check_wakes_after_day(conn_p6, pid, mock_span_thu, thu_ord)
        check(
            "p.6k non-weekly day does not run famine check",
            (wake_thu or {}).get("kind") != "famine",
            f"wake_thu={wake_thu}",
        )

        orig_held = span_engine._held_famine_counties
        try:
            span_engine._held_famine_counties = lambda c, p, econ_st=None: ["c_test_1", "c_test_2"]
            # every other wake off: a world with a letter already waiting for
            # the lord (the testbed) would wake on it first
            _only = {k: False for k in span_engine.DEFAULT_WAKES}
            mock_span_multi = {
                "wakes": {**_only, "famine": True},
                "done": 7,
                "start_day": wed_ord - 7,
                "seen_famine": [],
            }
            wake_wed1 = span_engine._check_wakes_after_day(conn_p6, pid, mock_span_multi, wed_ord)
            check(
                "p.6l two famine counties: first county wakes and only it is marked seen",
                (wake_wed1 or {}).get("kind") == "famine"
                and wake_wed1.get("ref") == "c_test_1"
                and mock_span_multi.get("seen_famine") == ["c_test_1"],
                f"wake={wake_wed1}, seen={mock_span_multi.get('seen_famine')}",
            )

            wake_wed2 = span_engine._check_wakes_after_day(conn_p6, pid, mock_span_multi, wed_ord + 7)
            check(
                "p.6m second famine county wakes on next weekly check",
                (wake_wed2 or {}).get("kind") == "famine"
                and wake_wed2.get("ref") == "c_test_2"
                and mock_span_multi.get("seen_famine") == ["c_test_1", "c_test_2"],
                f"wake={wake_wed2}, seen={mock_span_multi.get('seen_famine')}",
            )

            mock_span_blocked = {
                "wakes": {**_only, "famine": True, "health": True},
                "done": 7,
                "start_day": wed_ord - 7,
                "seen_famine": [],
                "seen_sick_until": 0,
            }
            orig_sick = span_engine._sick_until_of
            try:
                span_engine._sick_until_of = lambda c, p: wed_ord + 10
                wake_blocked = span_engine._check_wakes_after_day(conn_p6, pid, mock_span_blocked, wed_ord)
                check(
                    "p.6n when another wake fires first, famine counties are not marked seen",
                    (wake_blocked or {}).get("kind") == "sickened"
                    and mock_span_blocked.get("seen_famine") == [],
                    f"wake={wake_blocked}, seen={mock_span_blocked.get('seen_famine')}",
                )
            finally:
                span_engine._sick_until_of = orig_sick
        finally:
            span_engine._held_famine_counties = orig_held

    try:
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    shutil.rmtree(master_dir, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()

