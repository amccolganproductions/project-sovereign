"""Offline probe for `backend/db/visits.py` (visits epic, phase 1).

Pins the stay as ONE record (an EventNode of type 'visit') and the road it
rides on:

  * EventNode CREATE writes every string column (Kuzu law 10) and keeps its
    detail JSON small.
  * create -> verdict ok -> agree -> daily steps until riding: a real train
    (retinue, public=True, npc_visit, `visit_id` in its OWN key - never
    mission_id) -> arrival -> staying with depart_day = arrival + stay.
  * set_departure is the one writer: node, noble_visits, court_arrivals (and
    the steward word's `until`) agree afterwards.
  * noble_travel.daily_pass does NOT send a visit row home at midnight; the
    visit goes 'leaving' on depart_day, rides at the 18:00 tick (or a
    farewell) and the return trip is a real npc_return; the bed comes back.
  * the verdict: overlap refused (traveler; a host who is himself away), a
    vassal asking his LIEGE passes (guests._rules_verdict's rank_gap would not).
  * breakers: a war mid-stay breaks the visit and the whole party rides home;
    a dead guest mid-stay breaks it and his companions are sent home.
  * the realm-wide cap on riding visits slips an agreed visit a day.
  * _retinue never takes a soul with a visit of his own.
  * memory_hygiene: a long-finished visit is pruned, a live one is not.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import (guests, knights, memory_hygiene, noble_travel,  # noqa: E402
                visits, war_engine, world_paths)

PASSED = 0
FAILED = 0


def check(label, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS: {label}")
    else:
        FAILED += 1
        msg = f"  FAIL: {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
            if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="visits_probe_")
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _bed_of(conn, cid):
    row = _one(conn, "MATCH (:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
                     "RETURN b.id ORDER BY b.id LIMIT 1", {"id": cid})
    return row[0] if row else None


def _loc_of(conn, cid):
    row = _one(conn, "MATCH (:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    return row[0] if row else None


def _set_day(conn, d, minute=480):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})


def _journey(vid):
    for j in tick_engine._load_journeys():
        if j.get("visit_id") == vid:
            return j
    return None


def _row(vid):
    for r in noble_travel._load_visits():
        if r.get("visit_id") == vid:
            return r
    return None


def _create_test_war(conn, war_id, atk_title, def_title, started_day):
    war_engine.ensure_schema(conn)
    conn.execute(
        "CREATE (:WarNode {"
        "id: $id, cb: 'border', attacker_title: $atk, defender_title: $def, "
        "goal_title: $def, claimant_cid: '', started_day: $d, ended_day: 0, "
        "status: 'raging', outcome: '', score: 0, tier: 'realm', "
        "holy: false, detail: '{}', private: false"
        "})",
        {"id": war_id, "atk": atk_title, "def": def_title, "d": int(started_day)})


def _delete_test_war(conn, war_id):
    conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": war_id})


def _to_staying(conn, guest, host, day, stay=3, purpose="friendship"):
    """Drive one visit from create to 'staying' by the day passes. Returns
    (vid, day_now, journey_row_at_departure)."""
    rd = guests.road_days(conn, guest, visits.host_fort_of(conn, host))
    arrive = day + rd + 3
    vid = visits.create(conn, guest, host, purpose, arrive, stay, "guest")
    visits.agree(conn, vid)
    d = arrive - rd
    _set_day(conn, d)
    visits.daily_step(conn, d)
    j = _journey(vid)
    v = visits.get(conn, vid)
    if v["state"] == "riding" and j is not None:
        legs = max(1, len(j.get("itinerary") or []))
        d = d + legs + visits.ARRIVE_GRACE_DAYS
        _set_day(conn, d)
        visits.daily_step(conn, d)
    return vid, d, j


def main():
    db, conn, _work = _open_copy()
    try:
        locations = {}
        tick_engine.configure(conn, None, lambda: locations)
        knights._ensure_home_col(conn)
        guests._ensure_noble_travel(conn)
        war_engine.ensure_schema(conn)
        visits.ensure_schema(conn)

        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id ORDER BY p.id LIMIT 1")
        check("player exists", prow is not None)
        host = prow[0]
        host_fort = visits.host_fort_of(conn, host)
        check("host fort resolved", bool(host_fort), f"host_fort={host_fort}")
        today0 = guests._today_ord(conn)

        # ---- cast: distant landed rulers with a road, preferring a retinue
        ctx = war_engine.WarContext(conn, today0)
        host_realm = ctx.realm_of_character(host)
        cands = []
        for cid, tid in _rows(
                conn,
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE c.id <> $pid AND coalesce(c.is_dead, false) = false "
                "AND t.tier IN ['Count', 'Duke', 'King'] "
                "RETURN DISTINCT c.id, t.id ORDER BY c.id, t.id", {"pid": host}):
            g_fort = guests._fort_of_char(conn, cid)
            if not g_fort or g_fort == host_fort:
                continue
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            if guests._at_war_with(conn, host, cid):
                continue
            rd = guests.road_days(conn, cid, host_fort)
            if rd < 1 or any(x[0] == cid for x in cands):
                continue
            cands.append((cid, tid, g_fort, rd))
        check("found at least 4 distant rulers", len(cands) >= 4, f"n={len(cands)}")

        def _train(c):
            try:
                g, k = noble_travel._retinue(c[0], c[2], 2, "probe_pick")
                return len(g) + len(k)
            except Exception:
                return 0
        cands.sort(key=lambda c: -_train(c))
        foreign = [c for c in cands[1:] if ctx.realm_of_character(c[0]) != host_realm]
        g1, t1, f1, rd1 = cands[0]
        g4 = foreign[0] if foreign else cands[3]
        rest = [c for c in cands[1:] if c[0] != g4[0]]
        g2, g3 = rest[0], rest[1]
        if _train(cands[0]) == 0:
            from db import household_generator as hg
            for c in (cands[0], g4, g3):
                try:
                    hg.ensure_castle_household(conn, c[2])
                except Exception as exc:
                    print(f"  (note: could not staff {c[2]}: {exc})")

        # ------------------------------------------------------------------
        # 1. Kuzu law 10: no NULL string column on a visit CREATE; small detail
        # ------------------------------------------------------------------
        vnull = visits.create(conn, g1, host, "kin", today0 + 20, 3, "host")
        cols = [(r[1], r[2]) for r in _rows(conn, "CALL table_info('EventNode') RETURN *")]
        str_cols = [c for c, t in cols if str(t).upper() == "STRING"]
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e", {"id": vnull})
        nulls = []
        if row:
            props = row[0]
            for cname in str_cols:
                if props.get(cname) is None:
                    nulls.append(cname)
        check("EventNode visit CREATE leaves no STRING column NULL",
              row is not None and not nulls,
              f"null={nulls} cols={len(str_cols)}")
        det_raw = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                       {"id": vnull})[0]
        check("visit detail JSON stays under 1 KB", len(det_raw) < 1024, f"{len(det_raw)}")
        check("abs_minute is arrive_day * 1440 (the calendar reads it)",
              _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.abs_minute",
                   {"id": vnull})[0] == (today0 + 20) * 1440)
        visits.cancel(conn, vnull)
        check("cancel() ends a proposed visit",
              visits.get(conn, vnull)["state"] == "cancelled")

        # ------------------------------------------------------------------
        # 2. the full stay: g1
        # ------------------------------------------------------------------
        orig_bed = _bed_of(conn, g1)
        orig_loc = _loc_of(conn, g1)
        stay = 3
        arrive = today0 + rd1 + 3
        ok, why = visits.verdict(conn, g1, host, arrive, "friendship", stay)
        check("verdict ok for a distant, free, peaceful guest", ok, f"why={why}")
        vid = visits.create(conn, g1, host, "friendship", arrive, stay, "guest")
        check("a new visit is 'proposed'", visits.get(conn, vid)["state"] == "proposed")
        check("live_for finds the proposal for guest and host",
              any(v["id"] == vid for v in visits.live_for(conn, g1))
              and any(v["id"] == vid for v in visits.live_for(conn, host)))
        check("agree() moves proposed -> agreed", visits.agree(conn, vid)
              and visits.get(conn, vid)["state"] == "agreed")
        visits.facts_add(conn, vid, "note", "x")
        check("facts ledger holds a fact in its own column",
              visits.facts_of(conn, vid).get("note") == "x")

        d = arrive - rd1 - 1
        _set_day(conn, d)
        visits.daily_step(conn, d)
        check("daily step before the departure day leaves it 'agreed'",
              visits.get(conn, vid)["state"] == "agreed")
        d = arrive - rd1
        _set_day(conn, d)
        visits.daily_step(conn, d)
        v = visits.get(conn, vid)
        j = _journey(vid)
        check("on the departure day the visit is 'riding'", v["state"] == "riding", v["state"])
        check("a journey is registered for it (npc_visit)",
              j is not None and j.get("kind") == "npc_visit")
        check("the train is public (a lord's ride)", bool(j and j.get("public") is True))
        check("it carries NO mission_id (R1)",
              j is not None and not j.get("mission_id")
              and not (j.get("visit") or {}).get("mission_id"))
        party = (j or {}).get("party") or {}
        check("the train has a real retinue",
              bool((party.get("guards") or []) or (party.get("companions") or [])),
              f"party={party}")
        from db import arrivals
        check("arrivals.kind_for_visit calls it a 'noble'",
              arrivals.kind_for_visit(conn, (j or {}).get("visit") or {}) == "noble")
        check("the riding guest counts as away", g1 in noble_travel.away_cids(conn))

        legs = max(1, len((j or {}).get("itinerary") or []))
        d = d + legs + visits.ARRIVE_GRACE_DAYS
        _set_day(conn, d)
        visits.daily_step(conn, d)
        v = visits.get(conn, vid)
        r = _row(vid)
        check("arrival flips riding -> staying", v["state"] == "staying", v["state"])
        check("depart_day = arrival day + stay_days",
              v["depart_day"] == d + stay, f"depart={v.get('depart_day')} d={d}")
        check("the lodging row carries visit_id and the same depart_day",
              r is not None and r.get("depart_day") == v["depart_day"])
        check("no journey is left for a lodged guest", _journey(vid) is None)
        check("lodged_at sees him", g1 in guests.lodged_at(conn, host_fort))

        # set_departure: the one writer
        new_depart = v["depart_day"] + 2
        written = visits.set_departure(conn, vid, new_depart)
        v = visits.get(conn, vid)
        r = _row(vid)
        recs = [rec for rec in (guests.load_state(conn).get("court_arrivals") or {}).values()
                if isinstance(rec, dict) and rec.get("visitor_cid") == g1
                and rec.get("state") != "departed"]
        check("set_departure writes the node", written == new_depart
              and v["depart_day"] == new_depart and v["stay_days"] == new_depart - v["arrive_day"])
        check("set_departure moves the noble_visits row",
              r is not None and r.get("depart_day") == new_depart)
        check("set_departure moves arrivals' court_arrivals record",
              all(rec.get("depart_day") == new_depart for rec in recs),
              f"recs={[(x.get('depart_day')) for x in recs]}")
        wev = [rec.get("word_ev_id") for rec in recs if rec.get("word_ev_id")]
        if wev:
            from db import word
            w = ((word._load(conn, wev[0]) or {}).get("word") or {})
            check("set_departure moves the steward word's `until`",
                  w.get("until") == new_depart * 1440, f"until={w.get('until')}")
        else:
            print("  (note: no steward word on this arrival; `until` not checked)")

        # the midnight pass must NOT send a visit row home
        d_old = new_depart - 1
        _set_day(conn, d_old)
        visits.daily_step(conn, d_old)
        check("an extended stay is still 'staying' on the old depart day",
              visits.get(conn, vid)["state"] == "staying")
        d = new_depart
        _set_day(conn, d)
        try:
            noble_travel.daily_pass(d, [])
        except Exception as exc:
            print(f"  (note: noble_travel.daily_pass raised offline: {exc})")
        check("noble_travel.daily_pass leaves a visit row lodged (R4)",
              _row(vid) is not None and _journey(vid) is None)
        visits.daily_step(conn, d)
        check("on depart_day the visit is 'leaving'",
              visits.get(conn, vid)["state"] == "leaving",
              visits.get(conn, vid)["state"])
        check("he is still in the keep (row present, no return journey yet)",
              _row(vid) is not None and _journey(vid) is None)
        visits.tick(conn, d * 1440 + 17 * 60)
        check("the 17:00 tick does not send him", visits.get(conn, vid)["state"] == "leaving")
        visits.tick(conn, d * 1440 + 18 * 60)
        v = visits.get(conn, vid)
        jr = _journey(vid)
        check("the 18:00 tick releases him: done", v["state"] == "done", v["state"])
        check("a real return trip (npc_return) is on the road",
              jr is not None and jr.get("kind") == "npc_return"
              and jr.get("public") is True)
        check("the lodging row is gone", _row(vid) is None)
        check("the ledger entry is dropped at the terminal state",
              visits.facts_of(conn, vid) == {})
        if jr is not None:
            noble_travel.on_return_arrival(conn, jr, [])
            noble_travel._drop_visit_journey(vid)
        check("his own bed and place come back",
              _bed_of(conn, g1) == orig_bed and _loc_of(conn, g1) == orig_loc,
              f"bed={_bed_of(conn, g1)}/{orig_bed} loc={_loc_of(conn, g1)}/{orig_loc}")
        check("a second release does nothing", visits.release(conn, vid) == 0)

        # ------------------------------------------------------------------
        # 3. the verdict: overlap, a vassal asking his liege
        # ------------------------------------------------------------------
        day = d + 10
        _set_day(conn, day)
        rd2 = g2[3]
        arr2 = day + rd2 + 4
        x = visits.create(conn, g2[0], host, "kin", arr2, 3, "guest")
        visits.agree(conn, x)
        ok2, why2 = visits.verdict(conn, g2[0], host, arr2 + 1, "friendship", 3)
        check("overlap refused for the traveler's own second visit",
              (not ok2) and why2 == "overlap", f"{ok2}/{why2}")
        # CLEAR BY CONSTRUCTION: both windows carry the road each way
        # (visits.verdict: arrive-rd .. depart+rd), so "+40 days" overlapped
        # on a world whose g2 rides 19+ days (holloway-b56ab6). Start the new
        # window a week after the first one's return ride has ended.
        _clear = arr2 + 3 + 2 * int(rd2) + 7
        ok2b, why2b = visits.verdict(conn, g2[0], host, _clear, "friendship", 3)
        check("a clear window is fine", ok2b, f"why={why2b} road={rd2}")
        away_y = visits.create(conn, host, g3[0], "counsel", arr2, 3, "host")
        arr3 = max(arr2 + 1, day + g3[3] + 1)   # the road must allow it: only the overlap is under test
        ok3, why3 = visits.verdict(conn, g3[0], host, arr3, "friendship", 3)
        check("a host who is himself away as a guest is refused (overlap)",
              (not ok3) and why3 == "overlap", f"{ok3}/{why3}")
        visits.cancel(conn, away_y)
        # a host may receive several guests at once: g3 is free, host is only
        # hosting g2 (x, agreed) in those days - that is not a refusal
        ok3b, why3b = visits.verdict(conn, g3[0], host, arr3, "friendship", 3)
        check("a host already hosting another guest may receive a second",
              ok3b, f"why={why3b}")
        visits.cancel(conn, x)
        ok_far, why_far = visits.verdict(conn, g3[0], host, today0 - 1, "friendship", 3)
        check("an arrival sooner than the road allows is 'too_far'",
              (not ok_far) and why_far == "too_far", f"{ok_far}/{why_far}")

        # a vassal asking to visit his liege passes where rank_gap would refuse
        from db import lieges
        pair = None
        for cid, _t, _f, _rd in cands:
            lg = lieges.liege_of(conn, cid)
            if not lg or lg == cid or guests._is_dead_or_missing(conn, lg):
                continue
            if visits.host_fort_of(conn, lg) == guests._fort_of_char(conn, cid):
                continue
            okp, _w = visits.verdict(conn, cid, lg, today0 + 40, "homage", 3)
            if okp:
                pair = (cid, lg)
                break
        check("a vassal ASKING to visit his liege passes the visit verdict",
              pair is not None)
        if pair:
            rv_ok, rv_why = guests._rules_verdict(conn, pair[1], pair[0])
            print(f"  (info: the ceremony verdict for the same pair says "
                  f"{rv_ok}/{rv_why})")

        # ------------------------------------------------------------------
        # 4. breakers: war mid-stay -> the whole party rides home
        # ------------------------------------------------------------------
        day = day + 30
        _set_day(conn, day)
        vw, dw, jw = _to_staying(conn, g4[0], host, day)
        rw = _row(vw)
        check("(war) the foreign guest is staying", visits.get(conn, vw)["state"] == "staying",
              visits.get(conn, vw)["state"])
        companions = list((rw or {}).get("companions") or []) + list((rw or {}).get("guards") or [])
        enemy_top = ctx.realm_of_character(g4[0]) or g4[1]
        host_top = host_realm or _one(
            conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id LIMIT 1", {"c": host})[0]
        _create_test_war(conn, "war_probe_visit", host_top, enemy_top, dw)
        dw += 1
        _set_day(conn, dw)
        visits.daily_step(conn, dw)
        vb = visits.get(conn, vw)
        jb = _journey(vw)
        _delete_test_war(conn, "war_probe_visit")
        check("war mid-stay breaks the visit", vb["state"] == "broken" and vb.get("why") == "at_war",
              f"{vb['state']}/{vb.get('why')}")
        check("the whole party rides home (an npc_return with the same retinue)",
              jb is not None and jb.get("kind") == "npc_return"
              and set((jb.get("party") or {}).get("companions") or []) |
              set((jb.get("party") or {}).get("guards") or []) == set(companions),
              f"companions={companions}")
        check("the lodging row is gone after the break", _row(vw) is None)

        # finish g4's ride home, then: war while still RIDING turns the train back
        jb4 = _journey(vw)
        if jb4 is not None:
            noble_travel.on_return_arrival(conn, jb4, [])
            noble_travel._drop_visit_journey(vw)
        day = dw + 5
        _set_day(conn, day)
        rd4 = g4[3]
        arr4 = day + rd4 + 3
        vr4 = visits.create(conn, g4[0], host, "friendship", arr4, 3, "guest")
        visits.agree(conn, vr4)
        _set_day(conn, arr4 - rd4)
        visits.daily_step(conn, arr4 - rd4)
        j4 = _journey(vr4)
        check("(war, riding) the train is on the road out",
              visits.get(conn, vr4)["state"] == "riding" and j4 is not None
              and j4.get("kind") == "npc_visit")
        out_party = set((j4 or {}).get("party", {}).get("companions") or []) | \
            set((j4 or {}).get("party", {}).get("guards") or [])
        # past the halfway mark the train rides home from the far end of the road
        # (end_errand's rule); before it they are simply home again
        js_all = tick_engine._load_journeys()
        for jj in js_all:
            if jj.get("visit_id") == vr4:
                jj["minutes_done"] = int(jj["minutes_total"] * 0.7)
        tick_engine._save_journeys(js_all)
        _create_test_war(conn, "war_probe_ride", host_top, enemy_top, arr4)
        _set_day(conn, arr4 - rd4 + 1)
        visits.daily_step(conn, arr4 - rd4 + 1)
        _delete_test_war(conn, "war_probe_ride")
        j4b = _journey(vr4)
        check("(war, riding) war breaks it and the whole train turns for home",
              visits.get(conn, vr4)["state"] == "broken" and j4b is not None
              and j4b.get("kind") == "npc_return"
              and (set(j4b["party"].get("companions") or []) |
                   set(j4b["party"].get("guards") or [])) == out_party,
              f"{visits.get(conn, vr4)['state']} {(j4b or {}).get('kind')}")
        if j4b is not None:
            noble_travel.on_return_arrival(conn, j4b, [])
            noble_travel._drop_visit_journey(vr4)

        # banished from the host's county mid-stay: flagged, then broken; his people go home
        day = arr4 + 10
        _set_day(conn, day)
        vbn, dbn, _jb = _to_staying(conn, g4[0], host, day)
        rbn = _row(vbn)
        homes_b = dict((rbn or {}).get("home_locs") or {})
        comp_b = list((rbn or {}).get("companions") or []) + list((rbn or {}).get("guards") or [])
        from db import crime_actions
        county_b = crime_actions._county_up(conn, visits.get(conn, vbn)["host_fort"])
        visits.on_banished(conn, g4[0], county_b)
        check("banishment flags the live visit", bool(visits.get(conn, vbn).get("banished")),
              f"county={county_b}")
        _set_day(conn, dbn + 1)
        visits.daily_step(conn, dbn + 1)
        check("a guest banished from the host's county ends the visit (banished)",
              visits.get(conn, vbn)["state"] == "broken"
              and visits.get(conn, vbn).get("why") == "banished"
              and _row(vbn) is None and _journey(vbn) is None)
        check("his people are sent home, not left at the host's keep",
              all(_loc_of(conn, c) == homes_b.get(c) for c in comp_b if homes_b.get(c)))
        # the banishment is REMEMBERED: a NEW visit to that county is refused (leftover 3)
        day_nb = dbn + 2
        ok_nb, why_nb = visits.verdict(conn, g4[0], host, day_nb + 30, "friendship", 2)
        check("(banished) a soul banished from the host's county is refused a NEW visit there",
              not ok_nb and why_nb == "banished", f"{ok_nb} {why_nb}")
        check("(banished) ...the proposal check refuses it too, in plain words",
              visits.check_proposal(conn, g4[0], host, host, day_nb + 30, 2, "friendship") == (False, "banished")
              and "banished" in visits.reason_text("banished").lower(),
              str(visits.check_proposal(conn, g4[0], host, host, day_nb + 30, 2, "friendship")))
        check("(banished) ...the composer's options say so for him",
              visits.options(conn, host, g4[0])["modes"]["invite"]["code"] == "banished",
              str(visits.options(conn, host, g4[0])["modes"]["invite"]))
        check("(banished) ...and it is recorded against that county only",
              visits.banished_from(conn, g4[0], visits.get(conn, vbn)["host_fort"])
              and not visits.banished_from(conn, g3[0], visits.get(conn, vbn)["host_fort"]))

        # npc_answer / _willingness take a DECIDER: another soul answers for the player's seat
        # (leftover 5). The proposal is the guest's, so its answerer is the lord himself.
        dec = g2[0]
        guest5 = g3[0]
        vdc = visits.create(conn, guest5, host, "friendship", dbn + 40, 3, "guest")
        check("(decider) the player is never an NPC answerer without a decider",
              visits.answerer_cid(visits.get(conn, vdc)) == host and visits.npc_answer(conn, vdc) is None)
        r_dc = visits.npc_answer(conn, vdc, decider=dec)
        check("(decider) with one, the decider answers in the player's stead (answerer stays the seat)",
              r_dc is not None and r_dc.get("decider") == dec and r_dc.get("answerer") == host
              and r_dc.get("answer") in ("yes", "no", "another_time"), str(r_dc))
        vdc_v = visits.get(conn, vdc)

        def _set_regard(a, b, n):
            cur = visits._opinion(conn, a, b)
            if cur != n:
                visits._bump_opinion(conn, a, b, n - cur)
        _set_regard(dec, guest5, 60)
        p_hi, _n = visits._willingness(conn, vdc_v, host, dec)
        _set_regard(dec, guest5, -60)
        p_lo, _n = visits._willingness(conn, vdc_v, host, dec)
        check("(decider) the regard read is the DECIDER's for the other party",
              p_hi > p_lo + 0.3, f"hi={p_hi} lo={p_lo}")
        p_own, _n = visits._willingness(conn, vdc_v, host)
        p_own2, _n = visits._willingness(conn, vdc_v, host, None)
        check("(decider) without one the answerer's own regard is read, as before",
              p_own == p_own2, f"{p_own} {p_own2}")
        visits.cancel(conn, vdc)

        # a host who no longer holds the keep, and a proposal nobody answered
        day = dbn + 5
        _set_day(conn, day)
        vs = visits.create(conn, g3[0], host, "friendship", day + g3[3] + 6, 2, "guest")
        sv = visits.get(conn, vs)
        sv["host_fort"] = f1   # a fort the player does not hold
        visits._write(conn, sv)
        visits.agree(conn, vs)
        _set_day(conn, day + 1)
        visits.daily_step(conn, day + 1)
        check("a host who no longer holds host_fort breaks the visit (seat_lost)",
              visits.get(conn, vs)["state"] == "broken"
              and visits.get(conn, vs).get("why") == "seat_lost",
              f"{visits.get(conn, vs)['state']}/{visits.get(conn, vs).get('why')}")
        vl = visits.create(conn, g3[0], host, "friendship", day + g3[3] + 3, 2, "guest")
        _set_day(conn, day + 4)
        visits.daily_step(conn, day + 4)
        check("a proposal nobody answered by the departure day lapses",
              visits.get(conn, vl)["state"] == "lapsed", visits.get(conn, vl)["state"])

        # ------------------------------------------------------------------
        # 5. a dead guest mid-stay: companions are sent home, never stranded
        # ------------------------------------------------------------------
        day = guests._today_ord(conn) + 10
        _set_day(conn, day)
        vd, dd, jd = _to_staying(conn, g3[0], host, day)
        rd_ = _row(vd)
        check("(death) the guest is staying", visits.get(conn, vd)["state"] == "staying",
              visits.get(conn, vd)["state"])
        homes = dict((rd_ or {}).get("home_locs") or {})
        comp_d = [c for c in list((rd_ or {}).get("companions") or [])
                  + list((rd_ or {}).get("guards") or [])]
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": g3[0]})
        dd += 1
        _set_day(conn, dd)
        visits.daily_step(conn, dd)
        vdead = visits.get(conn, vd)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": g3[0]})
        # (the dead leader himself is left where he lay; put him back for the
        # scenarios that reuse him)
        if homes.get(g3[0]):
            noble_travel._place(g3[0], homes[g3[0]])
        check("a dead guest breaks the visit",
              vdead["state"] == "broken" and vdead.get("why") == "guest_dead",
              f"{vdead['state']}/{vdead.get('why')}")
        check("no lodging row or journey is left behind",
              _row(vd) is None and _journey(vd) is None)
        check("every companion is back at their own place",
              all(_loc_of(conn, c) == homes.get(c) for c in comp_d if homes.get(c)),
              f"{[(c, _loc_of(conn, c), homes.get(c)) for c in comp_d]}")

        # ------------------------------------------------------------------
        # 6. the cap on riding visits: an excess agreed visit waits a day
        # ------------------------------------------------------------------
        day = dd + 10
        _set_day(conn, day)
        rdc = g2[3]
        arrc = day + rdc + 3
        vc = visits.create(conn, g2[0], host, "friendship", arrc, 3, "guest")
        visits.agree(conn, vc)
        old_cap = visits.MAX_RIDING
        visits.MAX_RIDING = 0
        try:
            _set_day(conn, arrc - rdc)
            visits.daily_step(conn, arrc - rdc)
        finally:
            visits.MAX_RIDING = old_cap
        vcv = visits.get(conn, vc)
        check("over the cap the visit waits a day (agreed, arrive_day + 1)",
              vcv["state"] == "agreed" and vcv["arrive_day"] == arrc + 1
              and vcv["depart_day"] == arrc + 1 + 3 and _journey(vc) is None,
              f"{vcv['state']} arrive={vcv['arrive_day']}")
        visits.cancel(conn, vc)

        # ------------------------------------------------------------------
        # 7. a retinue never takes a soul with a visit of his own
        # ------------------------------------------------------------------
        fake = [("probe_g1", "G1", ["Guard"], True), ("probe_g2", "G2", ["Guard"], True),
                ("probe_g3", "G3", ["Guard"], True), ("probe_pl", "Pl", ["Player"], False)]
        real_roster = noble_travel._fort_roster
        noble_travel._fort_roster = lambda fort: list(fake)
        try:
            g_before, _c = noble_travel._retinue("probe_lead", "probe_fort", 2, "t")
            vv = visits.create(conn, "probe_g1", "probe_host", "kin", today0 + 400, 2, "host")
            g_after, _c2 = noble_travel._retinue("probe_lead", "probe_fort", 2, "t")
        finally:
            noble_travel._fort_roster = real_roster
        check("without a visit all three guards ride", set(g_before) == {"probe_g1", "probe_g2", "probe_g3"},
              f"{g_before}")
        check("a guard with a live visit of his own is left behind",
              "probe_g1" not in g_after and len(g_after) == 2, f"{g_after}")
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": vv})

        # ------------------------------------------------------------------
        # 7b. the ride home is a chip in the farewell (visits.ride_with): the
        #     day moves THROUGH set_departure, and no canned line is left
        # ------------------------------------------------------------------
        day = guests._today_ord(conn) + 10
        _set_day(conn, day)
        vi, di, _ji = _to_staying(conn, g2[0], host, day)
        dep = visits.get(conn, vi)["depart_day"]
        _set_day(conn, dep)
        visits.daily_step(conn, dep)
        vin = visits.get(conn, vi)
        rin = _row(vi)
        check("on depart_day he is 'leaving' and no invitation held him a day",
              vin["state"] == "leaving" and vin["depart_day"] == dep
              and not (rin or {}).get("invited"), f"{vin['state']}/{vin.get('depart_day')}/{dep}")
        check("the old leaving hook (and its canned line) is gone from noble_travel",
              not hasattr(noble_travel, "visit_leaving_hook"))
        real_offer = visits.ride_offer
        visits.ride_offer = lambda c, v: True
        try:
            inv = visits.ride_with(conn, vi)
        finally:
            visits.ride_offer = real_offer
        vin = visits.get(conn, vi)
        rin = _row(vi)
        check("ride_with holds him a day THROUGH set_departure",
              inv is not None and vin["state"] == "staying" and vin["depart_day"] == dep + 1
              and rin is not None and rin.get("depart_day") == dep + 1
              and rin.get("invited") is True, f"{vin['state']}/{vin.get('depart_day')}/{dep}")
        check("the standing invitation carries no canned line",
              "line" not in (noble_travel.pending_invite() or {"line": 1}))
        noble_travel.clear_invite()
        _set_day(conn, dep + 1)
        visits.daily_step(conn, dep + 1)
        check("the next day, his goodbye already said, he rides at once",
              visits.get(conn, vi)["state"] == "done" and _journey(vi) is not None
              and _journey(vi).get("kind") == "npc_return",
              f"{visits.get(conn, vi)['state']}")
        jfin = _journey(vi)
        noble_travel.on_return_arrival(conn, jfin, [])
        noble_travel._drop_visit_journey(vi)

        # a lodging row whose visit ended without it must not be kept forever
        day = guests._today_ord(conn) + 10
        _set_day(conn, day)
        vo, do, _jo = _to_staying(conn, g3[0], host, day)
        check("(orphan) a lodged visit row carries its visit_id",
              (_row(vo) or {}).get("visit_id") == vo)
        visits._terminal(conn, visits.get(conn, vo), "cancelled", "probe")
        _set_day(conn, do + 1)
        visits.daily_step(conn, do + 1)
        orow = next((r for r in noble_travel._load_visits() if r.get("leader") == g3[0]), None)
        check("(orphan) a row whose visit ended is untagged, so daily_pass can send him home",
              orow is not None and not orow.get("visit_id"))
        if orow is not None:
            # (the row stays for daily_pass; tidy it for the rest of the probe)
            noble_travel._save_visits([r for r in noble_travel._load_visits()
                                       if r.get("leader") != g3[0]])
            noble_travel._restore_home(orow, [])

        # ------------------------------------------------------------------
        # 7c. a real death (death_engine.kill) leaves nobody stranded
        # ------------------------------------------------------------------
        from db import death_engine
        day = guests._today_ord(conn) + 10
        _set_day(conn, day)
        vk, dk, _jk = _to_staying(conn, g2[0], host, day)
        rk = _row(vk)
        homes_k = dict((rk or {}).get("home_locs") or {})
        comp_k = list((rk or {}).get("companions") or []) + list((rk or {}).get("guards") or [])
        killed = death_engine.kill(conn, g2[0], "illness", at_minute=dk * 1440 + 600,
                                   locations={})
        check("(kill) the staying guest died", killed is not None)
        check("(kill) death_engine scrubbed his lodging row",
              _row(vk) is None)
        check("(kill) his companions stand at their own places, not at the host's",
              all(_loc_of(conn, c) == homes_k.get(c) for c in comp_k if homes_k.get(c)),
              f"{[(c, _loc_of(conn, c), homes_k.get(c)) for c in comp_k]}")
        _set_day(conn, dk + 1)
        visits.daily_step(conn, dk + 1)
        check("(kill) the day pass ends the visit as broken",
              visits.get(conn, vk)["state"] == "broken"
              and visits.get(conn, vk).get("why") == "guest_dead",
              f"{visits.get(conn, vk)['state']}/{visits.get(conn, vk).get('why')}")

        day = dk + 12
        _set_day(conn, day)
        rdr = rd1
        arr_r = day + rdr + 3
        vr = visits.create(conn, g1, host, "friendship", arr_r, 3, "guest")
        visits.agree(conn, vr)
        _set_day(conn, arr_r - rdr)
        visits.daily_step(conn, arr_r - rdr)
        check("(kill, riding) the guest is on the road",
              visits.get(conn, vr)["state"] == "riding" and _journey(vr) is not None)
        death_engine.kill(conn, g1, "illness", at_minute=(arr_r - rdr) * 1440 + 700,
                          locations={})
        check("(kill, riding) the dead leader's journey is dissolved",
              _journey(vr) is None)
        _set_day(conn, arr_r - rdr + 1)
        visits.daily_step(conn, arr_r - rdr + 1)
        check("(kill, riding) the day pass ends the visit as broken",
              visits.get(conn, vr)["state"] == "broken", visits.get(conn, vr)["state"])

        # ------------------------------------------------------------------
        # 8. memory hygiene: long-finished visits go, live ones stay
        # ------------------------------------------------------------------
        cur = guests._today_ord(conn)
        old = visits.create(conn, g1, host, "kin", cur - 200, 2, "host")
        o = visits.get(conn, old)
        o["why"] = ""
        visits._write(conn, o, "done")
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.created_date = $d",
                     {"id": old, "d": datetime.date.fromordinal(cur - 220)})
        recent = visits.create(conn, g1, host, "kin", cur - 3, 2, "host")
        visits._write(conn, visits.get(conn, recent), "done")
        live = visits.create(conn, g1, host, "kin", cur + 30, 2, "host")
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.created_date = $d",
                     {"id": live, "d": datetime.date.fromordinal(cur - 300)})
        memory_hygiene.prune_events(conn, None)
        check("a visit that ended long ago is pruned", visits.get(conn, old) is None)
        check("a recently finished visit is kept", visits.get(conn, recent) is not None)
        check("a live visit is never pruned (even with an old created_date)",
              visits.get(conn, live) is not None)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass

    print(f"\n{PASSED} passed, {FAILED} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
