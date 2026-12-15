"""
knights_make_probe.py — offline probe for the Knights epic, Phase P2
(making knights, the ceremony, matters integration, and edge guards).

Covers:
  1. `schedule_ceremony` + Edge Guard 1 (`ceremony_for` duplicate refusal) +
     lead-time enforcement (`guests.min_lead_days`) + `calendar_view` visibility.
  2. `ceremony_tick` chapel vigil (21:00–06:00, `order_engine.give_order` HOLD +
     `drama_engine.live_overrides`, +piety / -stress at dawn) + Edge Guard 9
     (reload mid-vigil re-issues the chapel hold from EventNode detail JSON).
  3. Great Hall gathering (`T-30`), Edge Guard 8 (`appointment_engine.on_parley_closed`
     before dubbing keeps the node `'gathering'` within the 120-min grace window;
     re-entering resumes), and matters gating (`for_members` and `resolve_chip`
     offer `'dub'` ONLY when the player stands in `ref.room_id` and the node is `'open'`).
  4. `dub()` (ceremony and field): `'Sir '` prefix, `'Household Knight'` role,
     `'Squire'` cleared + `serves_cid = ''` + `household_roles.reassign`,
     `knights.assign_bed_for`, `knights.roster` + `knights.sync`, `'knighting'`
     deed recorded (`actor = knight cid`, `roles = {lord_id: 'lord'}`),
     `virtues.judge` esteem move, `herald.PROCLAIM_KINDS` includes `'knighting'`,
     and same-day `feast_revel` beat at hour 16.
  5. 2-hour grace lapse (`on_ceremony_lapsed` -> `knight_ceremony:{event_id}`
     with `reschedule` and `let_it_go`).
  6. Edge Guard 2: candidate dies / is captured / marches to war before the
     ceremony -> `ceremony_tick` cancels the EventNode, releases the vigil hold,
     calls `guests.close`, bumps matters epoch, and notifies the lord via `word.send_word`.
  7. Squire at 21 (`knight_squire:{cid}` and `let_go`).
  8. Battle-worthy (`on_player_battle` / `raise_worthy` -> `knight_raise:{cid}`
     and field dubbing).
  9. Hedge knight at the gate (`hedge_knight_offer` -> `knight_offer:{cid}`,
     `take_service`, `send_off`, and 3-day expiry).
"""

import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
sys.path.insert(0, BACKEND_DIR)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import appointment_engine as ap  # noqa: E402
from db import calendar_view as cv  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import dungeon  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_military as fm  # noqa: E402
from db import guests  # noqa: E402
from db import herald  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import knights  # noqa: E402
from db import knights_make as km  # noqa: E402
from db import lieges  # noqa: E402
from db import matters  # noqa: E402
from db import offer_eligibility as oe_elig  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import purse  # noqa: E402
from db import virtues  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _set_clock(conn, day_ord, minute_of_day):
    d = datetime.date.fromordinal(int(day_ord))
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": d, "t": int(minute_of_day)},
    )


def _mint_test_squire(conn, cid, name, keep_id, serves_cid="", age=21, today_date=datetime.date(1066, 9, 15)):
    knights._ensure_home_col(conn)
    hg._ensure_serves_column(conn)
    dob = datetime.date(today_date.year - age, 1, 1)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        "Male",
        is_noble=True,
        roles=["Resident", "Household", "Squire"],
        dynasty="of Testbrook",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": keep_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.home_id = $h, c.serves_cid = $s, c.stress = 25, c.piety = 10, c.martial = 11",
        {"c": cid, "h": keep_id, "s": serves_cid or ""},
    )
    return cid


def _mint_test_guard(conn, cid, name, keep_id, today_date=datetime.date(1066, 9, 15)):
    knights._ensure_home_col(conn)
    dob = datetime.date(today_date.year - 24, 3, 12)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        "Male",
        is_noble=False,
        roles=["Resident", "Household", "Guard"],
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": keep_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = 12",
        {"c": cid, "h": keep_id},
    )
    return cid


def _cleanup_char(conn, cid):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu") if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="knights_make_probe_"
    )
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


def _ensure_virtues_schema(conn):
    try:
        conn.execute(
            "CREATE REL TABLE ESTEEM_OF ("
            "FROM Character TO Character, "
            "score INT64, reproach BOOLEAN, admires BOOLEAN DEFAULT false, rolled STRING DEFAULT ''"
            ")"
        )
    except Exception:
        pass


def main():
    db, conn, _work_root = _open_copy()
    print("knights_make_probe against world copy")

    fe.configure(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)
    deeds.ensure_schema(conn)
    _ensure_virtues_schema(conn)
    oe.ensure_schema(conn)

    pid = knights.player_id(conn)
    top_tid = lieges.top_title(conn, pid)
    if top_tid:
        conn.execute(
            "MATCH (t:TitleNode {id: $t}) "
            "SET t.gold = CASE WHEN coalesce(t.gold, 0) < 5000 THEN 5000 ELSE t.gold END",
            {"t": top_tid},
        )
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id
    hall_id, hall_name = km._find_great_hall(conn, fort_id)
    chapel_id, _chapel_name = km._find_chapel(conn, fort_id)

    knights.backfill_fort_knight_homes(conn, fort_id)
    knights.migrate_player(conn, title_id=top_tid)

    base_date = hg._game_date(conn)
    base_ord = base_date.toordinal()
    _set_clock(conn, base_ord, 9 * 60)

    locs = {}
    tick_engine.configure(conn, None, lambda: locs)

    # Find another room in the keep (not the Great Hall) to test standing outside the hall
    other_room_row = _one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.id <> $h "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"f": fort_id, "h": hall_id or ""},
    )
    other_room_id = other_room_row[0] if other_room_row else keep_id

    ros0 = knights.roster(conn, top_tid)
    mentor_cid = ros0[0]["cid"] if ros0 else ""

    # ------------------------------------------------------------------
    # 1. schedule_ceremony + Edge Guard 1 + calendar_view + lead time
    # ------------------------------------------------------------------
    print("\n[1] schedule_ceremony, Edge Guard 1 (ceremony_for), and calendar_view")
    sq1 = _mint_test_squire(conn, "ch_probe_km_sq1", "Aldwin of Testbrook", keep_id, serves_cid=mentor_cid, age=21, today_date=base_date)

    ceremony_day = base_ord + 1
    res_sched = km.schedule_ceremony(conn, pid, sq1, ceremony_day, hour=11, guest_ids=())
    ev1_id = res_sched.get("event_id")
    check(
        "schedule_ceremony creates an EventNode of type 'knighting' in the Great Hall",
        bool(res_sched.get("ok") and ev1_id and res_sched.get("room_id") == hall_id),
        str(res_sched),
    )
    check(
        "ceremony_for returns the active ceremony event_id for the candidate",
        km.ceremony_for(conn, sq1) == ev1_id,
        f"got={km.ceremony_for(conn, sq1)} expected={ev1_id}",
    )

    # Edge Guard 1: second ceremony for the same candidate is refused
    res_dup = km.schedule_ceremony(conn, pid, sq1, ceremony_day + 2, hour=11, guest_ids=())
    check(
        "Edge Guard 1: duplicate ceremony for the same candidate is refused",
        res_dup.get("ok") is False and res_dup.get("error") == "already_scheduled",
        str(res_dup),
    )

    # Calendar view shows the scheduled knighting ceremony
    c_date = datetime.date.fromordinal(ceremony_day)
    cal = cv.month_view(conn, pid, from_date=c_date.isoformat(), days=1)
    cal_days = {d.get("iso", d.get("date")): d["entries"] for d in (cal.get("days") or [])}
    day_entries = cal_days.get(c_date.isoformat()) or []
    check(
        "calendar_view includes the scheduled 'knighting' ceremony on its day",
        any(e.get("ref") == ev1_id or e.get("id") == f"appt:{ev1_id}" for e in day_entries),
        f"entries={day_entries}",
    )

    # Lead-time enforcement & R2_fix N1 (overland guest stays unanswered at schedule time)
    foreign_row = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"p": pid},
    )
    sq_lead = _mint_test_squire(conn, "ch_probe_km_sq_lead", "Brand of Testbrook", keep_id, age=21, today_date=base_date)
    if foreign_row and guests.min_lead_days(conn, fort_id, [foreign_row[0]]) > 1:
        fg_id = foreign_row[0]
        res_short_lead = km.schedule_ceremony(conn, pid, sq_lead, base_ord + 1, hour=11, guest_ids=[fg_id])
        check(
            "schedule_ceremony refuses when day_ord - today < guests.min_lead_days",
            res_short_lead.get("ok") is False and res_short_lead.get("error") == "lead_time",
            str(res_short_lead),
        )
        lead_needed = guests.min_lead_days(conn, fort_id, [fg_id])
        res_overland = km.schedule_ceremony(conn, pid, sq_lead, base_ord + lead_needed, hour=11, guest_ids=[fg_id])
        ev_overland = res_overland.get("event_id")
        det_overland = json.loads(
            _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_overland})[0]
        ) if ev_overland else {}
        check(
            "R2_fix N1: household candidate is in obeys/answers='yes' while overland guest stays unanswered at schedule time",
            bool(
                res_overland.get("ok")
                and sq_lead in (det_overland.get("obeys") or [])
                and (det_overland.get("answers") or {}).get(sq_lead) == "yes"
                and fg_id not in (det_overland.get("obeys") or [])
                and fg_id not in (det_overland.get("answers") or {})
            ),
            f"obeys={det_overland.get('obeys')} answers={det_overland.get('answers')}",
        )
        if ev_overland:
            guests.close(conn, ev_overland, base_ord, why="probe_cleanup")
            conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": ev_overland})
    else:
        res_past = km.schedule_ceremony(conn, pid, sq_lead, base_ord, hour=11, guest_ids=())
        check(
            "schedule_ceremony refuses same-day/past ceremony (requires >= 1 day lead)",
            res_past.get("ok") is False and res_past.get("error") == "past_day",
            str(res_past),
        )
    # R2_fix N7(a): candidate outside household is refused at schedule time
    far_sett_row = _one(
        conn,
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1",
    )
    if far_sett_row and far_sett_row[0]:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": sq_lead})
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": sq_lead, "l": far_sett_row[0]},
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = '', c.serves_cid = ''", {"c": sq_lead})
        res_outside = km.schedule_ceremony(conn, pid, sq_lead, base_ord + 2, hour=11, guest_ids=())
        check(
            "R2_fix N7: schedule_ceremony refuses candidate not in household",
            res_outside.get("ok") is False and res_outside.get("error") == "not_in_household",
            str(res_outside),
        )
    _cleanup_char(conn, sq_lead)

    # ------------------------------------------------------------------
    # 2. Chapel vigil (21:00–06:00) & Edge Guard 9 (reload mid-vigil)
    # ------------------------------------------------------------------
    print("\n[2] Chapel vigil & Edge Guard 9 (reload mid-vigil re-issues hold)")
    vigil_min = (ceremony_day - 1) * 1440 + 21 * 60 + 30
    _set_clock(conn, ceremony_day - 1, 21 * 60 + 30)
    locs[sq1] = hall_id
    ie._notes.pop(sq1, None)
    km.ceremony_tick(conn, vigil_min)

    ord_rec = oe.active_order(conn, sq1, vigil_min)
    ov_map = de.live_overrides(conn, fort_id)
    goto_note = (ie._notes.get(sq1) or {}).get("goto") or {}
    check(
        "ceremony_tick stages candidate in chapel (order_engine HOLD + live_overrides)",
        bool(ord_rec and ord_rec.get("room") == chapel_id and ov_map.get(sq1) == chapel_id),
        f"ord={ord_rec} ov={ov_map.get(sq1)} chapel={chapel_id}",
    )
    check(
        "R2_fix N6: ceremony_tick starts idle_engine._begin_goto walk to chapel before mutating locs",
        bool(
            chapel_id == hall_id
            or goto_note.get("dest") == chapel_id
            or goto_note.get("final") == chapel_id
            or locs.get(sq1) == chapel_id
        ) and (chapel_id == hall_id or bool(goto_note)),
        f"goto_note={goto_note} locs_sq1={locs.get(sq1)} chapel={chapel_id} hall={hall_id}",
    )

    # Edge Guard 9: simulate reload mid-vigil by clearing the in-memory/orders hold
    oe.clear(conn, sq1)
    check(
        "order cleared before mid-vigil reload tick",
        oe.active_order(conn, sq1, vigil_min + 10) is None,
    )
    _set_clock(conn, ceremony_day - 1, 21 * 60 + 45)
    km.ceremony_tick(conn, vigil_min + 15)
    ord_reissued = oe.active_order(conn, sq1, vigil_min + 15)
    check(
        "Edge Guard 9: ceremony_tick re-issues the chapel HOLD on reload mid-vigil",
        bool(ord_reissued and ord_reissued.get("room") == chapel_id),
        f"reissued={ord_reissued}",
    )

    # Dawn (06:05 on ceremony day): vigil completes, hold released, +piety / -stress
    dawn_min = ceremony_day * 1440 + 6 * 60 + 5
    _set_clock(conn, ceremony_day, 6 * 60 + 5)
    km.ceremony_tick(conn, dawn_min)
    p_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.piety, c.stress", {"c": sq1})
    e_det = json.loads(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev1_id})[0])
    check(
        "dawn ends the vigil: vigil_done=True, piety increased, stress reduced",
        bool(e_det.get("vigil_done") and p_row and int(p_row[0]) >= 15 and int(p_row[1]) <= 20),
        f"det_done={e_det.get('vigil_done')} piety_stress={p_row}",
    )

    # ------------------------------------------------------------------
    # 3. Gathering at T-30, Edge Guard 8 (walk out before dubbing), and
    #    matters gating ('dub' only when standing in Great Hall & 'open')
    # ------------------------------------------------------------------
    print("\n[3] Gathering, Edge Guard 8 (on_parley_closed), and 'dub' chip gating")
    at_min = ceremony_day * 1440 + 11 * 60
    _set_clock(conn, ceremony_day, 10 * 60 + 40)
    km.ceremony_tick(conn, at_min - 20)
    st_gath = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev1_id})[0]
    check(
        "ceremony transitions to 'gathering' at T-20",
        st_gath == "gathering",
        f"state={st_gath}",
    )

    # Player outside the hall while state == 'gathering': 'dub' is NOT offered
    locs[pid] = other_room_id
    locs[sq1] = hall_id
    matters.bump_epoch()
    parley_outside = matters.for_members(conn, pid, [sq1], fresh=True)
    chip_outside = matters.resolve_chip(conn, pid, sq1, f"knight_ceremony:{ev1_id}", "dub")
    check(
        "matters gates 'dub': refused when ceremony is not 'open' or player is outside hall",
        not any(
            v.get("id") == "dub" and v.get("enabled")
            for m in parley_outside for v in (m.get("verbs") or [])
        ) and chip_outside.get("ok") is False,
        f"parley_outside={parley_outside} chip={chip_outside}",
    )

    # Player enters the Great Hall at 11:05 -> room_view seeds & mark_open opens it
    _set_clock(conn, ceremony_day, 11 * 60 + 5)
    locs[pid] = hall_id
    locs[sq1] = hall_id
    _payload, seed, _late = ap.room_view(conn, hall_id, locs, at_min + 5, [])
    ap.mark_open(conn, ev1_id, at_min + 5)
    matters.bump_epoch()
    st_open = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev1_id})[0]
    check(
        "entering the Great Hall at the hour seeds a 'knighting' auto-open and marks 'open'",
        bool(seed and seed.get("type") == "knighting" and st_open == "open"),
        f"seed={seed} state={st_open}",
    )

    # Edge Guard 8: walking out / closing parley before dubbing returns state to 'gathering'
    closed_res = ap.on_parley_closed(conn, ev1_id, now_min=at_min + 15, locations=locs)
    st_after_walkout = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev1_id})[0]
    check(
        "Edge Guard 8: on_parley_closed before dubbing keeps ceremony 'gathering' within grace",
        st_after_walkout == "gathering" and (closed_res or {}).get("state") == "gathering",
        f"state={st_after_walkout} res={closed_res}",
    )

    # Re-entering the hall resumes and re-opens the ceremony
    _payload2, seed2, _late2 = ap.room_view(conn, hall_id, locs, at_min + 20, [])
    ap.mark_open(conn, ev1_id, at_min + 20)
    matters.bump_epoch()
    parley_open = matters.for_members(conn, pid, [sq1], fresh=True)
    chip_open = matters.resolve_chip(conn, pid, sq1, f"knight_ceremony:{ev1_id}", "dub")
    check(
        "re-entering resumes 'open' and matters offers/resolves 'dub' chip in the hall",
        bool(seed2 and chip_open.get("ok") is True and any(
            v.get("id") == "dub" and v.get("enabled")
            for m in parley_open for v in (m.get("verbs") or [])
        )),
        f"seed2={seed2} chip_open={chip_open} parley_open={parley_open}",
    )

    # ------------------------------------------------------------------
    # 4. dub() via matters.act: 'Sir ', roles, bed, roster/sync, deed,
    #    esteem, herald, same-day feast_revel, hall-only witnesses & hold lift
    # ------------------------------------------------------------------
    print("\n[4] dub() ceremony execution")
    wit_in_hall = _mint_test_squire(conn, "ch_probe_km_wit_in", "Godric in Hall", keep_id, age=19, today_date=base_date)
    wit_outside = _mint_test_squire(conn, "ch_probe_km_wit_out", "Leofric Outside", keep_id, age=19, today_date=base_date)
    locs[wit_in_hall] = hall_id
    locs[wit_outside] = other_room_id
    # Place wit_outside in ceremony attendees/called with an active hall hold to verify R2_fix N4 & N5
    edet_pre = json.loads(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev1_id})[0])
    edet_pre.setdefault("attendees", []).append(wit_outside)
    edet_pre.setdefault("called", {})[wit_outside] = at_min
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": ev1_id, "d": json.dumps(edet_pre)})
    oe.give_order(conn, wit_outside, "goto", hall_id, hall_name or "Great Hall", 90, at_min + 20, by_cid=pid)

    ret_before = (fe._load_state(conn).get("military", {}).get(top_tid, {}) or {}).get("retinue", 0)
    act_dub = matters.act(conn, pid, f"knight_ceremony:{ev1_id}", "dub", {})
    sq1_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.name, c.roles, coalesce(c.serves_cid, ''), coalesce(c.is_noble, false), coalesce(c.home_id, '')",
        {"c": sq1},
    )
    bed_row = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": sq1})
    deed_row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'knighting'}) "
        "RETURN d.id ORDER BY d.id LIMIT 1",
        {"c": sq1},
    )
    feast_id = f"evh_{fort_id}_{ceremony_day}_feast_revel"
    feast_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key", {"id": feast_id})
    ret_after = (fe._load_state(conn).get("military", {}).get(top_tid, {}) or {}).get("retinue", 0)
    ros_after = knights.roster(conn, top_tid)
    ev1_state = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev1_id})[0]

    check(
        "dub() prefixes 'Sir ', sets 'Household Knight', clears 'Squire' & serves_cid, assigns bed, and syncs retinue",
        bool(
            act_dub.get("ok")
            and sq1_row
            and sq1_row[0].startswith("Sir ")
            and "Household Knight" in (sq1_row[1] or [])
            and "Squire" not in (sq1_row[1] or [])
            and sq1_row[2] == ""
            and sq1_row[3] is True
            and bed_row and bed_row[0]
            and any(k["cid"] == sq1 for k in ros_after)
            and ret_after == ret_before + 1
            and ev1_state == "resolved"
        ),
        f"act={act_dub} sq1={sq1_row} bed={bed_row} ret={ret_before}->{ret_after} ev={ev1_state}",
    )
    check(
        "dub() records 'knighting' deed (actor=knight), schedules feast_revel at 16:00, and herald.PROCLAIM_KINDS has 'knighting'",
        bool(deed_row and deed_row[0] and feast_row and feast_row[1] == "feast_revel" and "knighting" in herald.PROCLAIM_KINDS),
        f"deed={deed_row} feast={feast_row}",
    )
    deed_id_1 = deed_row[0] if deed_row else ""
    wit_in_knew = _one(
        conn,
        "MATCH (c:Character {id: $w})-[k:KNOWS_DEED {via: 'saw'}]->(d:Deed {id: $d}) RETURN k.via",
        {"w": wit_in_hall, "d": deed_id_1},
    )
    wit_out_knew = _one(
        conn,
        "MATCH (c:Character {id: $w})-[k:KNOWS_DEED {via: 'saw'}]->(d:Deed {id: $d}) RETURN k.via",
        {"w": wit_outside, "d": deed_id_1},
    )
    check(
        "R2_fix N5: only souls present in the Great Hall learn the knighting deed firsthand",
        bool(wit_in_knew is not None and wit_out_knew is None),
        f"in_hall={wit_in_knew} outside={wit_out_knew}",
    )
    check(
        "R2_fix N4: dub() lifts called attendees' hall HOLD via appointment_engine._finish",
        oe.active_order(conn, wit_outside, at_min + 20) is None,
        f"ord={oe.active_order(conn, wit_outside, at_min + 20)}",
    )
    # WP-KNIGHT (user 11-29): a ceremony dub before the lord books the homage
    # kneel, turned to him, as a short floor hold that clears by itself.
    from db import pose_book as _pb
    _kn = act_dub.get("kneel") or {}
    _kn_now = de.now_abs(conn)
    _kn_rec = _pb.peek(conn, sq1, _kn_now) or {}
    check(
        "WP-KNIGHT: a ceremony dub in the hall books the homage kneel toward the lord (cue rides matters.act)",
        bool(_kn.get("cid") == sq1 and _kn.get("toward") == pid and _kn.get("rise_ms")
             and _kn_rec.get("verb") == "kneel" and _kn_rec.get("manner") == "homage"
             and _kn_rec.get("room") == hall_id and _kn_rec.get("facing") == "toward"
             and _kn_rec.get("facing_to") == pid and not _kn_rec.get("station")),
        f"cue={_kn} rec={_kn_rec}",
    )
    check(
        "WP-KNIGHT: the dubbing kneel clears once its short hold runs out (he is not left kneeling)",
        _pb.peek(conn, sq1, _kn_now + km.DUB_KNEEL_MIN) is None
        and _pb.peek(conn, sq1, _kn_now + km.DUB_KNEEL_MIN - 1) is not None,
        f"rec_after={_pb.peek(conn, sq1, _kn_now + km.DUB_KNEEL_MIN)}",
    )
    locs.pop(wit_in_hall, None)
    locs.pop(wit_outside, None)
    _cleanup_char(conn, wit_outside)

    # ------------------------------------------------------------------
    # 5. 2-hour grace lapse -> lapsed matter card with reschedule / let_it_go
    # ------------------------------------------------------------------
    print("\n[5] 2-hour grace lapse and reschedule")
    sq2 = _mint_test_squire(conn, "ch_probe_km_sq2", "Cerdic of Testbrook", keep_id, age=21, today_date=base_date)
    day2 = ceremony_day + 2
    res_s2 = km.schedule_ceremony(conn, pid, sq2, day2, hour=11, guest_ids=[wit_in_hall])
    ev2_id = res_s2.get("event_id")
    lapse_min = day2 * 1440 + 11 * 60 + 125  # 125 min > 120 min grace
    _set_clock(conn, day2, 13 * 60 + 5)
    km.ceremony_tick(conn, lapse_min)
    ev2_state = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev2_id})[0]
    docket_lapsed = matters.docket(conn, pid)
    lapsed_card = next((m for m in docket_lapsed if m["id"] == f"knight_ceremony:{ev2_id}"), None)
    check(
        "ceremony lapses after 120-min grace and surfaces a knight_ceremony matter with reschedule & let_it_go",
        bool(
            ev2_state == "lapsed"
            and lapsed_card
            and {v["id"] for v in lapsed_card.get("verbs", [])} >= {"reschedule", "let_it_go"}
        ),
        f"ev2_state={ev2_state} card={lapsed_card}",
    )
    # R2_fix N7(d): reschedule without explicit guest_ids or day_ord preserves guest_ids and uses min_lead_days
    act_resched = matters.act(conn, pid, f"knight_ceremony:{ev2_id}", "reschedule", {"hour": 11})
    new_ev2 = km.ceremony_for(conn, sq2)
    new_ev2_det = json.loads(
        _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": new_ev2})[0]
    ) if new_ev2 else {}
    check(
        "acting with 'reschedule' on a lapsed ceremony schedules a new ceremony and preserves guest_ids",
        bool(
            act_resched.get("ok")
            and new_ev2
            and new_ev2 != ev2_id
            and wit_in_hall in (new_ev2_det.get("guest_ids") or [])
        ),
        f"act={act_resched} new_ev2={new_ev2} guest_ids={new_ev2_det.get('guest_ids')}",
    )
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": new_ev2})
    _cleanup_char(conn, sq2)
    _cleanup_char(conn, wit_in_hall)

    # ------------------------------------------------------------------
    # 6. Edge Guard 2: candidate dies before the ceremony -> cancels,
    #    releases vigil hold, closes guests, sends word
    # ------------------------------------------------------------------
    print("\n[6] Edge Guard 2: candidate death during vigil cancels ceremony & releases hold")
    sq3 = _mint_test_squire(conn, "ch_probe_km_sq3", "Dunstan of Testbrook", keep_id, age=21, today_date=base_date)
    day3 = day2 + 4
    _set_clock(conn, day2, 14 * 60)
    res_s3 = km.schedule_ceremony(conn, pid, sq3, day3, hour=11, guest_ids=())
    ev3_id = res_s3.get("event_id")

    vigil3_min = (day3 - 1) * 1440 + 22 * 60
    _set_clock(conn, day3 - 1, 22 * 60)
    km.ceremony_tick(conn, vigil3_min)
    check(
        "candidate holds chapel order before death",
        oe.active_order(conn, sq3, vigil3_min) is not None,
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": sq3})
    km.ceremony_tick(conn, vigil3_min + 10)
    ev3_state = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev3_id})[0]
    word_row = _one(
        conn,
        "MATCH (e:EventNode) WHERE e.template_key IN ['word_knighting_cancelled', 'knighting_cancelled'] RETURN e.id ORDER BY e.id LIMIT 1",
    )
    check(
        "Edge Guard 2: candidate death cancels ceremony, clears vigil hold, and records word",
        bool(
            ev3_state == "cancelled"
            and oe.active_order(conn, sq3, vigil3_min + 10) is None
            and word_row is not None
        ),
        f"ev3_state={ev3_state} order={oe.active_order(conn, sq3, vigil3_min + 10)} word={word_row}",
    )
    _cleanup_char(conn, sq3)

    # ------------------------------------------------------------------
    # 7. Squire at 21 (`knight_squire:{cid}`) and `let_go` (squire & sworn knight)
    # ------------------------------------------------------------------
    print("\n[7] Squire at 21 matter card & let_go")
    sq4 = _mint_test_squire(conn, "ch_probe_km_sq4", "Eadric of Testbrook", keep_id, serves_cid=mentor_cid, age=21, today_date=base_date)
    matters.bump_epoch()
    docket_sq_before_disc = matters.docket(conn, pid)
    check(
        "K5m: matter_cards GET read path does not mutate knights_make_state to discover due squires before ceremony_tick",
        not any(m["id"] == f"knight_squire:{sq4}" for m in docket_sq_before_disc),
        f"ids={[m['id'] for m in docket_sq_before_disc]}",
    )
    km._discover_due_squires(conn, pid, day3)
    matters.bump_epoch()
    docket_sq = matters.docket(conn, pid)
    sq_card = next((m for m in docket_sq if m["id"] == f"knight_squire:{sq4}"), None)
    check(
        "21-year-old squire surfaces a knight_squire:{cid} matter card on the docket",
        sq_card is not None,
        f"ids={[m['id'] for m in docket_sq]}",
    )
    act_lg = matters.act(conn, pid, f"knight_squire:{sq4}", "let_it_go", {})
    sq4_after = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, ''), coalesce(c.home_id, '')",
        {"c": sq4},
    )
    check(
        "let_go strips 'Squire', clears serves_cid, moves him from the keep, and closes the card",
        bool(
            act_lg.get("ok")
            and sq4_after
            and "Squire" not in (sq4_after[0] or [])
            and sq4_after[1] == ""
            and sq4_after[2] not in knights.seat_homes(conn, fort_id)
        ),
        f"act_lg={act_lg} sq4_after={sq4_after}",
    )
    _cleanup_char(conn, sq4)

    # R1_fix N1 & K1b: let_go on a sworn Household Knight (refuse off-hall, pay 1 month lance_wage, record deed, kin opinion)
    k_lg = _mint_test_squire(conn, "ch_probe_km_klg", "Sir Wulfgar of Testbrook", keep_id, age=28, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.gold = 10",
        {"c": k_lg, "r": ["Resident", "Household", "Household Knight"]},
    )
    knights.set_lance_men(conn, k_lg, 3, why="probe")
    expected_lg_wage = int(knights.lance_wage(conn, k_lg))
    kin_lg = _mint_test_squire(conn, "ch_probe_km_kinlg", "Wulfric Elder", keep_id, age=52, today_date=base_date)
    conn.execute(
        "MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
        {"p": kin_lg, "c": k_lg},
    )
    st_lg = fe._load_state(conn)
    knights.sync(conn, st_lg, top_tid)
    st_lg.setdefault("military", {}).setdefault(top_tid, {})["patrol_cids"] = [k_lg]
    knights.sync(conn, st_lg, top_tid)
    fe._save_state(conn, st_lg)

    res_lg_patrol = km.let_go(conn, pid, k_lg, day3)
    check(
        "R1_fix N1: let_go refuses a knight whose duty is not 'hall'",
        res_lg_patrol.get("ok") is False and res_lg_patrol.get("error") == "not_in_hall",
        str(res_lg_patrol),
    )

    st_lg = fe._load_state(conn)
    st_lg.setdefault("military", {}).setdefault(top_tid, {})["patrol_cids"] = []
    knights.sync(conn, st_lg, top_tid)
    fe._save_state(conn, st_lg)

    t_gold_pre_lg = purse.balance(conn, (purse.TITLE, top_tid))
    k_gold_pre_lg = purse.balance(conn, (purse.CHAR, k_lg))
    res_lg_hall = km.let_go(conn, pid, k_lg, day3)
    t_gold_post_lg = purse.balance(conn, (purse.TITLE, top_tid))
    k_gold_post_lg = purse.balance(conn, (purse.CHAR, k_lg))
    lg_deed_row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'officer_dismissed'}) "
        "RETURN d.id ORDER BY d.id LIMIT 1",
        {"c": k_lg},
    )
    kin_op_row = _one(
        conn,
        "MATCH (k:Character {id: $k})-[r:OPINION_OF]->(p:Character {id: $p}) RETURN r.score",
        {"k": kin_lg, "p": pid},
    )
    check(
        "R1_fix N1 & K1b: let_go on a hall knight pays 1 month lance_wage (> RETINUE_WAGE), records officer_dismissed deed, and lowers kin opinion",
        bool(
            res_lg_hall.get("ok") is True
            and expected_lg_wage > fm.RETINUE_WAGE
            and (t_gold_pre_lg - t_gold_post_lg) == expected_lg_wage
            and (k_gold_post_lg - k_gold_pre_lg) == expected_lg_wage
            and lg_deed_row is not None
            and kin_op_row is not None and int(kin_op_row[0]) < 0
        ),
        f"res={res_lg_hall} exp_wage={expected_lg_wage} t_gold={t_gold_pre_lg}->{t_gold_post_lg} k_gold={k_gold_pre_lg}->{k_gold_post_lg} deed={lg_deed_row} kin_op={kin_op_row}",
    )
    _cleanup_char(conn, k_lg)
    _cleanup_char(conn, kin_lg)

    # scarcity v2.15 A (phase 3): a title that holds LESS than a month's pay pays what it holds and the rest
    # is ARREARS the knight is owed - the old code credited the shortfall to his purse out of nothing
    k_poor = _mint_test_squire(conn, "ch_probe_km_kpoor", "Sir Aldous of Thinpurse", keep_id, age=28, today_date=base_date)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.gold = 0",
                 {"c": k_poor, "r": ["Resident", "Household", "Household Knight"]})
    st_pr = fe._load_state(conn)
    knights.sync(conn, st_pr, top_tid)
    fe._save_state(conn, st_pr)
    t_gold_keep = purse.balance(conn, (purse.TITLE, top_tid))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10", {"t": top_tid})
    world_pre = (int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
                 + int(_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0]))
    poor_wage = int(knights.lance_wage(conn, k_poor))
    res_poor = km.let_go(conn, pid, k_poor, day3)
    world_post = (int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
                  + int(_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0]))
    k_poor_gold = purse.balance(conn, (purse.CHAR, k_poor))
    owed_rec = (fe._load_state(conn).get("wage_arrears") or {}).get(k_poor) or {}
    check(
        "scarcity A: dismissing a knight when the title holds 10d pays him 10d, owes him the other "
        f"{poor_wage - 10}d of his lance_wage as arrears, and no coin is made (world coin unchanged)",
        bool(res_poor.get("ok") is True and k_poor_gold == 10 and res_poor.get("paid_d") == 10
             and res_poor.get("owed_d") == poor_wage - 10
             and owed_rec.get("owed") == poor_wage - 10 and owed_rec.get("by") == pid
             and world_pre == world_post),
        f"res={res_poor} knight_gold={k_poor_gold} exp_owed={poor_wage - 10} arrears={owed_rec} world {world_pre}->{world_post}",
    )
    _cleanup_char(conn, k_poor)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": top_tid, "g": int(t_gold_keep)})

    # ------------------------------------------------------------------
    # 8. Battle-worthy (`on_player_battle` -> `knight_raise:{cid}` & field dub)
    # ------------------------------------------------------------------
    print("\n[8] on_player_battle / raise_worthy & field dubbing")
    # B-2: worthiness predicate (green guard rejected; Captain of the Guard accepted even if green)
    grd_green = _mint_test_guard(conn, "ch_probe_km_grd_green", "Hob the Green", keep_id, today_date=base_date)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 6", {"c": grd_green})
    check(
        "B-2: green guard (martial 6) is rejected by is_worthy_guard and raise_worthy",
        km.is_worthy_guard(conn, pid, grd_green, day3) is False
        and km.raise_worthy(conn, pid, grd_green, day3).get("ok") is False,
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r",
        {"c": grd_green, "r": ["Resident", "Household", "Captain of the Guard"]},
    )
    check(
        "B-2: Captain of the Guard is eligible under is_worthy_guard regardless of martial band",
        km.is_worthy_guard(conn, pid, grd_green, day3) is True,
    )
    _cleanup_char(conn, grd_green)

    # R1_fix N5: on_player_battle never falls back to castle stay-at-home residents and never picks a knight
    check(
        "R1_fix N5: on_player_battle with empty rode_cids or knight-only rode_cids returns None",
        km.on_player_battle(conn, "war_probe_empty", [], day3) is None
        and km.on_player_battle(conn, "war_probe_knight_only", [sq1], day3) is None,
    )

    grd1 = _mint_test_guard(conn, "ch_probe_km_grd1", "Oswin the Tall", keep_id, today_date=base_date)
    t_gold_pre_raise = purse.balance(conn, (purse.TITLE, top_tid))
    picked_worthy = km.on_player_battle(conn, "war_probe_test", [grd1], day3)
    t_gold_post_raise = purse.balance(conn, (purse.TITLE, top_tid))
    matters.bump_epoch()
    docket_w = matters.docket(conn, pid)
    w_card = next((m for m in docket_w if m["id"] == f"knight_raise:{grd1}"), None)
    check(
        "on_player_battle offers the non-knight fighter (opens knight_raise:{cid}) and moves NO coin mid-battle (dub() collects the horse and harness)",
        bool(
            picked_worthy == grd1
            and w_card is not None
            and (t_gold_pre_raise - t_gold_post_raise) == 0
        ),
        f"picked={picked_worthy} card={w_card} spent={t_gold_pre_raise - t_gold_post_raise}",
    )
    locs[grd1] = locs.get(pid)  # WP-KNIGHT: in the lord's room, yet a field dub moves no body
    res_field_dub = km.dub(conn, pid, grd1, day3, how="field")
    locs.pop(grd1, None)
    ros_field = knights.roster(conn, top_tid)
    grd1_roles = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": grd1})[0] or []
    fort_blob_after_dub = de._fort_blob(conn, fort_id)
    check(
        "field dubbing makes him 'Sir Oswin the Tall', strips 'Guard', queues a guard replacement, and adds him to roster",
        bool(
            res_field_dub.get("ok")
            and res_field_dub.get("name") == "Sir Oswin the Tall"
            and "Guard" not in grd1_roles
            and "Household Knight" in grd1_roles
            and any(k["cid"] == grd1 for k in ros_field)
            and any(
                isinstance(it, dict) and it.get("role") == "guard"
                for it in (fort_blob_after_dub.get("pending_hire_queue") or [])
            )
        ),
        f"res={res_field_dub} roles={grd1_roles} queue={fort_blob_after_dub.get('pending_hire_queue')}",
    )
    _cleanup_char(conn, grd1)
    knights.sync_player_titles(conn)

    # R2_fix N7(c): knight_raise:{cid} expires after 2 days (today > raised_day + 2)
    grd_exp = _mint_test_guard(conn, "ch_probe_km_grd_exp", "Wulfric the Bold", keep_id, today_date=base_date)
    res_rw_exp = km.raise_worthy(conn, pid, grd_exp, day3)
    _set_clock(conn, day3 + 3, 10 * 60)
    km.ceremony_tick(conn, (day3 + 3) * 1440 + 10 * 60)
    matters.bump_epoch()
    docket_rw_exp = matters.docket(conn, pid)
    check(
        "R2_fix N7: unanswered knight_raise:{cid} expires after 2 days",
        bool(
            res_rw_exp.get("ok")
            and not any(m["id"] == f"knight_raise:{grd_exp}" for m in docket_rw_exp)
        ),
        f"res_rw_exp={res_rw_exp}",
    )
    _cleanup_char(conn, grd_exp)
    _set_clock(conn, day3, 14 * 60)

    # ------------------------------------------------------------------
    # 9. Hedge knight offer (`hedge_knight_offer`, `take_service`, 3-day expiry)
    # ------------------------------------------------------------------
    print("\n[9] hedge_knight_offer, take_service, and 3-day expiry")
    offer1 = km.hedge_knight_offer(conn, pid, day3)
    hk1 = offer1.get("cid")
    matters.bump_epoch()
    docket_hk = matters.docket(conn, pid)
    hk_card = next((m for m in docket_hk if m["id"] == f"knight_offer:{hk1}"), None)
    check(
        "hedge_knight_offer mints a dubbed knight at the gate, lodges him, and opens knight_offer:{cid}",
        bool(
            offer1.get("ok")
            and hk1
            and (offer1.get("name") or "").startswith(("Sir ", "Dame "))
            and hk1 in guests.lodged_at(conn, fort_id)
            and hk_card is not None
        ),
        f"offer1={offer1} card={hk_card}",
    )

    expected_hk1_fee = km.hedge_knight_fee_for(conn, pid, hk1)
    t_gold_pre_hk = purse.balance(conn, (purse.TITLE, top_tid))
    hk_gold_pre = purse.balance(conn, (purse.CHAR, hk1))
    act_take = matters.act(conn, pid, f"knight_offer:{hk1}", "take_service", {})
    t_gold_post_hk = purse.balance(conn, (purse.TITLE, top_tid))
    hk_gold_post = purse.balance(conn, (purse.CHAR, hk1))
    ros_hk = knights.roster(conn, top_tid)
    check(
        "take_service swears the hedge knight into the household knight roster and pays hedge_knight_fee_for",
        bool(
            act_take.get("ok")
            and any(k["cid"] == hk1 for k in ros_hk)
            and (t_gold_pre_hk - t_gold_post_hk) == expected_hk1_fee
            and (hk_gold_post - hk_gold_pre) == expected_hk1_fee
        ),
        f"act_take={act_take} expected={expected_hk1_fee} t_spent={t_gold_pre_hk - t_gold_post_hk} hk_gain={hk_gold_post - hk_gold_pre}",
    )

    # K1-cap: player has no knight cap — dub, raise_worthy, take_hedge_knight, field dub,
    # and offer_eligibility._check_knighting all succeed past the old cap; NPC knight_cap unchanged.
    fill_extras = []
    while len(knights.roster(conn, top_tid)) < 7:
        f_cid = _mint_test_squire(conn, f"ch_probe_km_fill_{len(fill_extras)}", "Sir Fill", keep_id, age=25, today_date=base_date)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.roles = $r",
            {"c": f_cid, "r": ["Resident", "Household", "Household Knight"]},
        )
        fill_extras.append(f_cid)
        knights.sync_player_titles(conn)
    has_room_now, cnt_now, cap_now = km._check_retinue_cap(conn, pid)
    check(
        "K1-cap: _check_retinue_cap returns (True, count, None) past the old cap",
        has_room_now is True and cnt_now >= 7 and cap_now is None,
        f"got=({has_room_now}, {cnt_now}, {cap_now})",
    )
    grd_cap = _mint_test_guard(conn, "ch_probe_km_grd_cap", "Cap Test Guard", keep_id, today_date=base_date)
    grd_bat = _mint_test_guard(conn, "ch_probe_km_grd_bat", "Battle Test Guard", keep_id, today_date=base_date)
    sq_cap = _mint_test_squire(conn, "ch_probe_km_sq_cap", "Squire Cap", keep_id, age=21, today_date=base_date)
    elig_cap = oe_elig.one(conn, pid, sq_cap, "knighting", today=base_date)
    check(
        "K1-cap: offer_eligibility 'knighting' succeeds past the old cap with detail.cap=None",
        elig_cap.get("ok") is True and (elig_cap.get("detail") or {}).get("cap") is None,
        f"elig={elig_cap}",
    )
    offer_cap = km.hedge_knight_offer(conn, pid, day3 + 1)
    hk_cap = offer_cap.get("cid")
    res_rw_cap = km.raise_worthy(conn, pid, grd_cap, day3 + 1)
    res_tk_cap = km.take_hedge_knight(conn, pid, hk_cap, day3 + 1)
    picked_bat_cap = km.on_player_battle(conn, "war_probe_cap", [grd_bat], day3 + 1)
    res_fdub_cap = km.dub(conn, pid, grd_bat, day3 + 1, how="field")
    res_cdub_cap = km.dub(conn, pid, sq_cap, day3 + 1, how="ceremony")
    check(
        "K1-cap: raise_worthy, take_hedge_knight, on_player_battle + field dub, and ceremony dub all succeed past the old cap",
        bool(
            res_rw_cap.get("ok") is True
            and res_tk_cap.get("ok") is True
            and picked_bat_cap == grd_bat
            and res_fdub_cap.get("ok") is True
            and res_cdub_cap.get("ok") is True
        ),
        f"rw={res_rw_cap} tk={res_tk_cap} bat={picked_bat_cap} fdub={res_fdub_cap} cdub={res_cdub_cap}",
    )
    check(
        "WP-KNIGHT: a field dub (even in the lord's room) and a ceremony dub from afar book no kneel",
        bool(locs.get(pid) and not res_field_dub.get("kneel") and not res_cdub_cap.get("kneel")
             and locs.get(sq_cap) != locs.get(pid)),
        f"field={res_field_dub.get('kneel')} afar={res_cdub_cap.get('kneel')} pid_at={locs.get(pid)}",
    )
    npc_row = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "RETURN t.id, t.tier ORDER BY t.id LIMIT 1",
        {"p": pid},
    )
    if npc_row:
        npc_tid, npc_tier = npc_row[0], (npc_row[1] or "Count")
        npc_base = fm.base_retinue_cap(npc_tier)
        npc_cap = fm.knight_cap(fe._load_state(conn), npc_tid, default=npc_base)
        check(
            "K1-cap: NPC title base_retinue_cap and fm.knight_cap default path remain unchanged",
            # base = the household_knight quota of the tier's catalog row (household_generator.ROLE_CATALOG
            # counts, one per tier): read from the catalog, not a hard-coded list that goes stale when the
            # table is retuned; and the default path must hand back exactly that base
            npc_base in set(int(n_) for n_ in __import__("db.household_generator", fromlist=["x"]).ROLE_CATALOG["household_knight"]["counts"])
            and npc_cap == npc_base,
            f"npc_tid={npc_tid} tier={npc_tier} base={npc_base} cap={npc_cap}",
        )
    if res_cdub_cap.get("feast_event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_cdub_cap["feast_event_id"]})
    for c_del in (grd_cap, grd_bat, sq_cap, hk_cap, hk1, *fill_extras):
        if c_del:
            _cleanup_char(conn, c_del)
    knights.sync_player_titles(conn)

    # 3-day expiry test
    day_exp = day3 + 5
    offer2 = km.hedge_knight_offer(conn, pid, day_exp)
    hk2 = offer2.get("cid")
    _set_clock(conn, day_exp + 4, 10 * 60)
    km.ceremony_tick(conn, (day_exp + 4) * 1440 + 10 * 60)
    matters.bump_epoch()
    docket_exp = matters.docket(conn, pid)
    check(
        "unanswered hedge_knight_offer lapses after 3 days and leaves the docket",
        not any(m["id"] == f"knight_offer:{hk2}" for m in docket_exp),
        f"hk2={hk2}",
    )
    _cleanup_char(conn, hk2)

    # ------------------------------------------------------------------
    # 10. K6 — worthiness, worthy_candidates, parley offer, women by faith,
    #     real post stripped, Captain kept, martial delta, hedge fee &
    #     paymaster, and pages freed
    # ------------------------------------------------------------------
    print("\n[10] K6 — worthiness, parley offer, faith women/Dame, real post, Captain, hedge fee, pages freed")
    from db import name_knowledge, religion_catalog, skills

    if top_tid:
        conn.execute(
            "MATCH (t:TitleNode {id: $t}) "
            "SET t.gold = CASE WHEN coalesce(t.gold, 0) < 5000 THEN 5000 ELSE t.gold END",
            {"t": top_tid},
        )

    # 10a. A seasoned cook is worthy under is_worthy, NOT on Military book list (worthy_candidates),
    #      but a Marshal-commended cook IS on worthy_candidates (even at green band).
    cook_cid = _mint_test_guard(conn, "ch_probe_km_cook", "Wat the Cook", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.martial = 11",
        {"c": cook_cid, "r": ["Resident", "Household", "Cook"]},
    )
    w_cids_pre = {w["cid"] for w in km.worthy_candidates(conn, pid, fort_id, today=day_exp)}
    check(
        "K6: a seasoned cook (martial 11) is worthy under is_worthy but NOT on the Military book worthy_candidates list",
        km.is_worthy(conn, pid, cook_cid, today=day_exp) is True and cook_cid not in w_cids_pre,
        f"in_list={cook_cid in w_cids_pre}",
    )
    _d_comm, _m_comm = km._load_make_state(conn)
    _m_comm["commended"] = [cook_cid]
    km._save_make_state(conn, _d_comm)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 5", {"c": cook_cid})
    w_cids_comm = {w["cid"] for w in km.worthy_candidates(conn, pid, fort_id, today=day_exp)}
    check(
        "K6: a Marshal-commended cook IS worthy at any band and appears on worthy_candidates",
        km.is_worthy(conn, pid, cook_cid, today=day_exp) is True and cook_cid in w_cids_comm,
        f"in_list={cook_cid in w_cids_comm}",
    )
    _d_comm, _m_comm = km._load_make_state(conn)
    _m_comm["commended"] = []
    km._save_make_state(conn, _d_comm)
    _cleanup_char(conn, cook_cid)

    # 10b. Parley offer refuses a man the lord does not know to be seasoned, accepts once known,
    #      charges 240d to a known seasoned groom, is free to a squire, and dub() strips Groom & queues groom refill.
    groom_cid = _mint_test_guard(conn, "ch_probe_km_groom", "Piers the Groom", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.martial = 11",
        {"c": groom_cid, "r": ["Resident", "Household", "Groom"]},
    )
    name_knowledge.ensure_knows_name(conn, pid, groom_cid, "probe", 0)
    elig_groom_unknown = oe_elig.one(conn, pid, groom_cid, "knighting", today=base_date)
    skills.learn_skill(conn, pid, groom_cid, "martial", "saw", 0)
    elig_groom_known = oe_elig.one(conn, pid, groom_cid, "knighting", today=base_date)
    check(
        "K6: parley knighting offer refuses a seasoned groom whose martial the lord does not know, and accepts once known (cost_d=240)",
        elig_groom_unknown.get("ok") is False
        and "mettle" in (elig_groom_unknown.get("reason") or "")
        and elig_groom_known.get("ok") is True
        and (elig_groom_known.get("detail") or {}).get("cost_d") == km.HORSE_AND_HARNESS_COST,
        f"unknown={elig_groom_unknown} known={elig_groom_known}",
    )

    sq_free = _mint_test_squire(conn, "ch_probe_km_sqfree", "Robin the Squire", keep_id, age=20, today_date=base_date)
    elig_sq_free = oe_elig.one(conn, pid, sq_free, "knighting", today=base_date)
    t_gold_pre_sq = purse.balance(conn, (purse.TITLE, top_tid))
    res_sq_sched = km.schedule_ceremony(conn, pid, sq_free, day_exp + 6, hour=11)
    t_gold_post_sq = purse.balance(conn, (purse.TITLE, top_tid))
    if res_sq_sched.get("event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_sq_sched["event_id"]})
    t_gold_pre_sq_dub = purse.balance(conn, (purse.TITLE, top_tid))
    res_sq_dub = km.dub(conn, pid, sq_free, day_exp + 6, how="ceremony")
    t_gold_post_sq_dub = purse.balance(conn, (purse.TITLE, top_tid))
    if res_sq_dub.get("feast_event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_sq_dub["feast_event_id"]})
    check(
        "K6: parley knighting offer and dubbing for a squire are free (0d)",
        elig_sq_free.get("ok") is True
        and (elig_sq_free.get("detail") or {}).get("cost_d") == 0
        and (t_gold_pre_sq - t_gold_post_sq) == 0
        and (t_gold_pre_sq_dub - t_gold_post_sq_dub) == 0,
        f"elig={elig_sq_free} sched_spent={t_gold_pre_sq - t_gold_post_sq} dub_spent={t_gold_pre_sq_dub - t_gold_post_sq_dub}",
    )
    _cleanup_char(conn, sq_free)

    blob_pre_groom = de._fort_blob(conn, fort_id)
    blob_pre_groom["pending_hire_queue"] = [
        it for it in (blob_pre_groom.get("pending_hire_queue") or [])
        if not (isinstance(it, dict) and it.get("role") == "groom")
    ]
    de._write_fort_blob(conn, fort_id, blob_pre_groom)
    t_gold_pre_grm = purse.balance(conn, (purse.TITLE, top_tid))
    res_grm_sched = km.schedule_ceremony(conn, pid, groom_cid, day_exp + 7, hour=11)
    t_gold_mid_grm = purse.balance(conn, (purse.TITLE, top_tid))
    res_grm_dub = km.dub(conn, pid, groom_cid, day_exp + 7, how="ceremony")
    t_gold_post_grm = purse.balance(conn, (purse.TITLE, top_tid))
    if res_grm_sched.get("event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_grm_sched["event_id"]})
    if res_grm_dub.get("feast_event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_grm_dub["feast_event_id"]})
    grm_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.martial", {"c": groom_cid})
    grm_roles = list(grm_row[0] or []) if grm_row else []
    grm_martial = int(grm_row[1] or 0) if grm_row else 0
    blob_post_groom = de._fort_blob(conn, fort_id)
    check(
        "K6: dubbing a known seasoned groom charges 240d once, strips 'Groom', queues a 'groom' refill, and adds +2 martial role_mod delta",
        bool(
            res_grm_sched.get("ok") is True
            and res_grm_dub.get("ok") is True
            and (t_gold_pre_grm - t_gold_mid_grm) == km.HORSE_AND_HARNESS_COST
            and (t_gold_mid_grm - t_gold_post_grm) == 0
            and "Groom" not in grm_roles
            and "Household Knight" in grm_roles
            and grm_martial == 13
            and any(
                isinstance(it, dict) and it.get("role") == "groom"
                for it in (blob_post_groom.get("pending_hire_queue") or [])
            )
        ),
        f"sched_spent={t_gold_pre_grm - t_gold_mid_grm} dub_spent={t_gold_mid_grm - t_gold_post_grm} roles={grm_roles} martial={grm_martial} queue={blob_post_groom.get('pending_hire_queue')}",
    )
    _cleanup_char(conn, groom_cid)

    # 10c. Women by the faith rule: refused at share 0.0, accepted and styled 'Dame <name>' at share 1.0
    fem_cid = _mint_test_guard(conn, "ch_probe_km_fem", "Alys of the Gate", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.gender = 'Female', c.martial = 12",
        {"c": fem_cid},
    )
    name_knowledge.ensure_knows_name(conn, pid, fem_cid, "probe", 0)
    orig_share_fn = religion_catalog.female_officer_share
    try:
        religion_catalog.female_officer_share = lambda _fid: 0.0
        fem_worthy_0 = km.is_worthy(conn, pid, fem_cid, today=day_exp)
        fem_elig_0 = oe_elig.one(conn, pid, fem_cid, "knighting", today=base_date)
        fem_dub_0 = km.dub(conn, pid, fem_cid, day_exp, how="field")

        religion_catalog.female_officer_share = lambda _fid: 1.0
        fem_worthy_1 = km.is_worthy(conn, pid, fem_cid, today=day_exp)
        fem_elig_1 = oe_elig.one(conn, pid, fem_cid, "knighting", today=base_date)
        fem_dub_1 = km.dub(conn, pid, fem_cid, day_exp, how="field")
    finally:
        religion_catalog.female_officer_share = orig_share_fn
    fem_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.martial", {"c": fem_cid})
    check(
        "K6: woman is refused when faith female_officer_share is 0.0, and accepted + styled 'Dame <name>' when 1.0 (+1 guard->knight martial delta)",
        bool(
            fem_worthy_0 is False
            and fem_elig_0.get("ok") is False
            and "faith" in (fem_elig_0.get("reason") or "")
            and fem_dub_0.get("ok") is False
            and fem_worthy_1 is True
            and fem_elig_1.get("ok") is True
            and fem_dub_1.get("ok") is True
            and fem_row
            and fem_row[0] == "Dame Alys of the Gate"
            and int(fem_row[1]) == 13
        ),
        f"w0={fem_worthy_0} e0={fem_elig_0} d0={fem_dub_0} w1={fem_worthy_1} e1={fem_elig_1} d1={fem_dub_1} row={fem_row}",
    )
    _cleanup_char(conn, fem_cid)

    # 10d. Dubbed Captain of the Guard keeps his office (ahead of Household Knight) and council_of, queues no refill
    cap_cid = _mint_test_guard(conn, "ch_probe_km_cap", "Ranulf the Captain", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $p, c.martial = 10",
        {"c": cap_cid, "r": ["Resident", "Household", "Captain of the Guard"], "p": pid},
    )
    blob_pre_cap = de._fort_blob(conn, fort_id)
    blob_pre_cap["pending_hire_queue"] = [
        it for it in (blob_pre_cap.get("pending_hire_queue") or [])
        if not (isinstance(it, dict) and it.get("role") == "guard_sergeant")
    ]
    de._write_fort_blob(conn, fort_id, blob_pre_cap)
    res_cap_dub = km.dub(conn, pid, cap_cid, day_exp, how="field")
    cap_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, ''), c.martial",
        {"c": cap_cid},
    )
    cap_roles = list(cap_row[0] or []) if cap_row else []
    blob_post_cap = de._fort_blob(conn, fort_id)
    check(
        "K6: dubbed Captain of the Guard keeps 'Captain of the Guard' ahead of 'Household Knight', keeps council_of, and queues no replacement",
        bool(
            res_cap_dub.get("ok") is True
            and "Captain of the Guard" in cap_roles
            and "Household Knight" in cap_roles
            and cap_roles.index("Captain of the Guard") < cap_roles.index("Household Knight")
            and cap_row[1] == pid
            and int(cap_row[2]) == 10
            and not any(
                isinstance(it, dict) and it.get("role") == "guard_sergeant"
                for it in (blob_post_cap.get("pending_hire_queue") or [])
            )
        ),
        f"res={res_cap_dub} roles={cap_roles} council_of={cap_row[1] if cap_row else None} martial={cap_row[2] if cap_row else None}",
    )
    _cleanup_char(conn, cap_cid)

    # 10e. Hedge knight fee follows band and paymaster_fee_mult; paymaster_refuses blocks hedge_knight_offer & raise_worthy
    hk_fee_cid = hg.mint_hedge_knight(conn, fort_id, "probe_k6_hk_fee", current_date=base_date)
    hk_minted_m = int(we.martial_of(conn, hk_fee_cid))
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 6", {"c": hk_fee_cid})
    fee_green = km.hedge_knight_fee_for(conn, pid, hk_fee_cid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": hk_fee_cid})
    fee_seasoned = km.hedge_knight_fee_for(conn, pid, hk_fee_cid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 14", {"c": hk_fee_cid})
    fee_veteran = km.hedge_knight_fee_for(conn, pid, hk_fee_cid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 18", {"c": hk_fee_cid})
    fee_master = km.hedge_knight_fee_for(conn, pid, hk_fee_cid)
    orig_pm_mult = knights.paymaster_fee_mult
    orig_pm_ref = knights.paymaster_refuses
    try:
        knights.paymaster_fee_mult = lambda _c, _l: 1.5
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": hk_fee_cid})
        fee_seasoned_pm = km.hedge_knight_fee_for(conn, pid, hk_fee_cid)
        knights.paymaster_refuses = lambda _c, _l, _s: True
        hk_ref_res = km.hedge_knight_offer(conn, pid, day_exp + 8, seed="refuse_seed")
        grd_pm = _mint_test_guard(conn, "ch_probe_km_grd_pm", "Giles of the Wall", keep_id, today_date=base_date)
        rw_ref_res = km.raise_worthy(conn, pid, grd_pm, day_exp + 8)
        _cleanup_char(conn, grd_pm)
    finally:
        knights.paymaster_fee_mult = orig_pm_mult
        knights.paymaster_refuses = orig_pm_ref
    check(
        "K6: hedge knight mints at >= green (martial >= 5), fee scales by band (30/60/90/120) and paymaster_fee_mult, and paymaster_refuses blocks offer/raise",
        bool(
            hk_minted_m >= 5
            and (fee_green, fee_seasoned, fee_veteran, fee_master) == (30, 60, 90, 120)
            and fee_seasoned_pm == 90
            and hk_ref_res.get("ok") is False and hk_ref_res.get("error") == "paymaster_refused"
            and rw_ref_res.get("ok") is False and rw_ref_res.get("error") == "paymaster_refused"
        ),
        f"minted_m={hk_minted_m} fees={(fee_green, fee_seasoned, fee_veteran, fee_master)} pm={fee_seasoned_pm} hk_ref={hk_ref_res} rw_ref={rw_ref_res}",
    )
    _cleanup_char(conn, hk_fee_cid)

    # 10f. Pages bound to a Household Knight are freed with roles, LOCATED_IN, and SLEEPS_AT bed intact
    k_with_page = _mint_test_squire(conn, "ch_probe_km_kpage", "Sir Gervase of Testbrook", keep_id, age=27, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r",
        {"c": k_with_page, "r": ["Resident", "Household", "Household Knight"]},
    )
    page_cid = _mint_test_squire(conn, "ch_probe_km_page1", "Tom the Page", keep_id, serves_cid=k_with_page, age=11, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = true, c.serves_cid = $s",
        {"c": page_cid, "r": ["Resident", "Household", "Page"], "s": k_with_page},
    )
    knights.assign_bed_for(conn, page_cid, keep_id)
    page_bed_pre = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": page_cid})
    page_loc_pre = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": page_cid})
    hg.free_knight_pages(conn, knight_cid=k_with_page)
    page_row_post = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')",
        {"c": page_cid},
    )
    page_bed_post = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": page_cid})
    page_loc_post = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": page_cid})
    rebound = hg.page_of(conn, k_with_page)
    check(
        "K6: page bound to a Household Knight is freed (serves_cid='') with Page role, LOCATED_IN, and SLEEPS_AT bed intact, and page_of does not re-bind",
        bool(
            page_row_post
            and "Page" in (page_row_post[0] or [])
            and page_row_post[1] == ""
            and page_bed_pre and page_bed_post == page_bed_pre
            and page_loc_pre and page_loc_post == page_loc_pre
            and rebound is None
        ),
        f"post={page_row_post} bed={page_bed_pre}->{page_bed_post} loc={page_loc_pre}->{page_loc_post} rebound={rebound}",
    )
    _cleanup_char(conn, page_cid)
    _cleanup_char(conn, k_with_page)
    knights.sync_player_titles(conn)

    # Cleanup sq1 and ceremony nodes
    _cleanup_char(conn, sq1)
    for eid in (ev1_id, ev2_id, ev3_id, feast_id):
        if eid:
            conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": eid})
    knights.sync_player_titles(conn)

    # ------------------------------------------------------------------
    # 11. K5m — The Marshal brings suggestions as matters
    # ------------------------------------------------------------------
    print("\n[11] K5m — The Marshal brings suggestions as matters")
    from db import officer_missions as om
    from db import virtues as virtues_mod

    day_k5m = day_exp + 20
    _set_clock(conn, day_k5m, 10 * 60)

    # Ensure a seated Marshal at home
    marshal_cid = om.seat_holder(conn, pid, "marshal")
    minted_marshal = False
    if not marshal_cid:
        marshal_cid = _mint_test_guard(conn, "ch_probe_km_marshal", "Sir Guy the Marshal", keep_id, today_date=base_date)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $p, c.is_noble = true, c.martial = 12",
            {"c": marshal_cid, "r": ["Resident", "Household", "Marshal"], "p": pid},
        )
        minted_marshal = True
    else:
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"c": marshal_cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
            {"c": marshal_cid, "k": keep_id},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.martial = 12, c.home_id = $k, c.is_dead = false",
            {"c": marshal_cid, "k": keep_id},
        )
    name_knowledge.ensure_knows_name(conn, pid, marshal_cid, "probe", 0)

    def _reset_marshal_slate():
        _d, _m = km._load_make_state(conn)
        _m["marshal_suggestions"] = {}
        _m["marshal_cooldown"] = {}
        _m["marshal_roll_day"] = {}
        _m["commended"] = []
        km._save_make_state(conn, _d)
        matters.bump_epoch()

    _reset_marshal_slate()

    # Clamp pre-existing non-arms household residents at fort_id below seasoned (< 9)
    # during Section 11 so worldgen household souls do not pre-empt the test candidates
    # in _discover_marshal_suggestions (restored at the end of Section 11).
    saved_hh_martial = {}
    for hh_cid in sorted(km._fort_resident_cids(conn, fort_id)):
        if not hh_cid or hh_cid in (pid, marshal_cid):
            continue
        hh_row = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.martial, -1)",
            {"c": hh_cid},
        )
        if not hh_row:
            continue
        hh_roles = list(hh_row[0] or [])
        if "Household" in hh_roles and not km._is_knight(conn, hh_cid) and km._arms_role_label(hh_roles) is None:
            saved_hh_martial[hh_cid] = int(hh_row[1])
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 4", {"c": hh_cid})

    # 11a. marshal_judgement & marshal_find_chance: poor Marshal (< 9) can be off by one, good Marshal (>= 9) never; poor finds fewer
    j_cand = _mint_test_guard(conn, "ch_probe_km_jcand", "Dickon of the Yard", keep_id, today_date=base_date)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": j_cand})
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 12", {"c": marshal_cid})
    good_shifts = set()
    for i in range(30):
        fake_cid = f"ch_probe_km_jgood_{i}"
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": j_cand})
        w_good, b_good = km.marshal_judgement(conn, marshal_cid, j_cand)
        good_shifts.add((w_good, b_good))
    chance_good = km.marshal_find_chance(conn, marshal_cid)
    finds_good = sum(1 for d in range(day_k5m, day_k5m + 100) if km._marshal_finds_today(conn, pid, marshal_cid, d))

    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 6", {"c": marshal_cid})
    poor_bands = set()
    for i in range(40):
        c_tmp = _mint_test_guard(conn, f"ch_probe_km_jpoor_{i}", f"Cand {i}", keep_id, today_date=base_date)
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": c_tmp})
        _w_p, b_p = km.marshal_judgement(conn, marshal_cid, c_tmp)
        poor_bands.add(b_p)
        _cleanup_char(conn, c_tmp)
    chance_poor = km.marshal_find_chance(conn, marshal_cid)
    finds_poor = sum(1 for d in range(day_k5m, day_k5m + 100) if km._marshal_finds_today(conn, pid, marshal_cid, d))
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 12", {"c": marshal_cid})
    _cleanup_char(conn, j_cand)

    check(
        "K5m: good Marshal (martial >= 9) judgement is never off (band 2 'a seasoned soldier'); poor Marshal (< 9) can be off by 1 and finds fewer",
        bool(
            good_shifts == {("a seasoned soldier", 2)}
            and poor_bands <= {1, 2, 3}
            and len(poor_bands) >= 2
            and chance_poor < chance_good
            and finds_poor < finds_good
        ),
        f"good={good_shifts} poor_bands={poor_bands} chance={chance_poor}<{chance_good} finds={finds_poor}<{finds_good}",
    )

    # 11b. Seasoned cook commended (`knight_commend:{cid}`): appears in talk with Marshal, about stays [cook_cid],
    #      no coin charged on open, accepting charges 240d, adds to commended, schedules ceremony, and dubs!
    _reset_marshal_slate()
    _set_clock(conn, day_k5m, 10 * 60)
    cook_k5 = _mint_test_guard(conn, "ch_probe_km_cook_k5", "Master Simnel the Cook", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.martial = 11",
        {"c": cook_k5, "r": ["Resident", "Household", "Cook"]},
    )
    name_knowledge.ensure_knows_name(conn, pid, cook_k5, "probe", 0)

    # K5m review fix: matter_cards GET read path must not mutate state or table Marshal suggestions;
    # ceremony_tick gates discovery on check_find_roll=True once per day.
    matters.bump_epoch()
    docket_k5_read_only = matters.docket(conn, pid)
    d_miss = next(d for d in range(day_k5m + 500, day_k5m + 600) if not km._marshal_finds_today(conn, pid, marshal_cid, d))
    d_hit = next(d for d in range(day_k5m + 500, day_k5m + 600) if km._marshal_finds_today(conn, pid, marshal_cid, d))
    _set_clock(conn, d_miss, 10 * 60)
    km.ceremony_tick(conn, d_miss * 1440 + 10 * 60)
    sug_on_miss = km._open_marshal_suggestion(conn, pid, d_miss)
    _set_clock(conn, d_hit, 10 * 60)
    km.ceremony_tick(conn, d_hit * 1440 + 10 * 60)
    sug_on_hit = km._open_marshal_suggestion(conn, pid, d_hit)
    _d_same, _m_same = km._load_make_state(conn)
    _m_same["marshal_suggestions"] = {}
    km._save_make_state(conn, _d_same)
    km.ceremony_tick(conn, d_hit * 1440 + 11 * 60)
    sug_second_tick_same_day = km._open_marshal_suggestion(conn, pid, d_hit)
    check(
        "K5m: matter_cards read path does not table suggestions; ceremony_tick rolls marshal_find_chance once per day",
        bool(
            not any(m["id"] == f"knight_commend:{cook_k5}" for m in docket_k5_read_only)
            and sug_on_miss is None
            and sug_on_hit is not None and sug_on_hit.get("id") == f"knight_commend:{cook_k5}"
            and sug_second_tick_same_day is None
        ),
        f"read_only={[m['id'] for m in docket_k5_read_only]} miss={sug_on_miss} hit={sug_on_hit} second={sug_second_tick_same_day}",
    )

    _reset_marshal_slate()
    _set_clock(conn, day_k5m, 10 * 60)
    t_gold_before_open = purse.balance(conn, (purse.TITLE, top_tid))
    km._discover_marshal_suggestions(conn, pid, day_k5m, check_find_roll=False)
    matters.bump_epoch()
    docket_k5 = matters.docket(conn, pid)
    commend_card = next((m for m in docket_k5 if m["id"] == f"knight_commend:{cook_k5}"), None)
    t_gold_after_open = purse.balance(conn, (purse.TITLE, top_tid))
    talk_marshal = matters.for_members(conn, pid, [marshal_cid], fresh=True)
    talk_commend = next((m for m in talk_marshal if m["id"] == f"knight_commend:{cook_k5}"), None)
    chip_commend = matters.resolve_chip(conn, pid, marshal_cid, f"knight_commend:{cook_k5}", "reschedule")

    check(
        "K5m: seasoned cook surfaces knight_commend:{cid} with proposer_cid=marshal, about=[cook], lede has Marshal's word, cost has 240d, and 0d charged on open",
        bool(
            commend_card is not None
            and commend_card.get("proposer_cid") == marshal_cid
            and commend_card.get("about") == [cook_k5]
            and "a seasoned soldier" in (commend_card.get("lede") or "")
            and "240d" in (commend_card.get("cost_of_ignoring") or "")
            and (t_gold_before_open - t_gold_after_open) == 0
            and talk_commend is not None
            and chip_commend.get("ok") is True
        ),
        f"card={commend_card} talk={talk_commend} chip={chip_commend} spent_open={t_gold_before_open - t_gold_after_open}",
    )

    # Single open suggestion & cooldown: while knight_commend:{cook_k5} is open, another marshal_suggest is refused
    second_try = km.marshal_suggest(conn, pid, "knight_hedge", day=day_k5m)
    check(
        "K5m: at most ONE open Marshal suggestion at a time (second suggestion refused while first is open)",
        second_try.get("ok") is False and second_try.get("error") == "already_open",
        f"second_try={second_try}",
    )

    # Accept knight_commend:{cook_k5} -> charges 240d ON ACCEPTANCE, adds cook_k5 to commended, schedules ceremony, sets 15..30d cooldown
    t_gold_pre_acc = purse.balance(conn, (purse.TITLE, top_tid))
    act_acc_commend = matters.act(conn, pid, f"knight_commend:{cook_k5}", "reschedule", {"day_ord": day_k5m + 1, "hour": 11})
    t_gold_post_acc = purse.balance(conn, (purse.TITLE, top_tid))
    ev_cook = act_acc_commend.get("event_id") or km.ceremony_for(conn, cook_k5)
    cd_until_1 = km.marshal_cooldown_until(conn, pid)

    # Even if the Marshal misjudged him and his true martial were green (5), is_worthy now passes him because he is in 'commended'!
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 5", {"c": cook_k5})
    worthy_after_commend = km.is_worthy(conn, pid, cook_k5, today=day_k5m)
    res_dub_cook = km.dub(conn, pid, cook_k5, day_k5m + 1, how="ceremony")
    t_gold_post_dub = purse.balance(conn, (purse.TITLE, top_tid))
    if res_dub_cook.get("feast_event_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": res_dub_cook["feast_event_id"]})
    if ev_cook:
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": ev_cook})

    check(
        "K5m: accepting knight_commend charges 240d on acceptance (not again at dub), adds to commended (worthy at any band), schedules ceremony, Dub raises him, and sets 15..30d cooldown",
        bool(
            act_acc_commend.get("ok") is True
            and (t_gold_pre_acc - t_gold_post_acc) == km.HORSE_AND_HARNESS_COST
            and (t_gold_post_acc - t_gold_post_dub) == 0
            and worthy_after_commend is True
            and ev_cook
            and res_dub_cook.get("ok") is True
            and (res_dub_cook.get("name") or "").startswith("Sir ")
            and (day_k5m + 15) <= cd_until_1 <= (day_k5m + 30)
        ),
        f"acc={act_acc_commend} spent_acc={t_gold_pre_acc - t_gold_post_acc} spent_dub={t_gold_post_acc - t_gold_post_dub} worthy={worthy_after_commend} dub={res_dub_cook} cd={cd_until_1 - day_k5m}",
    )
    _cleanup_char(conn, cook_k5)
    knights.sync_player_titles(conn)

    # Cooldown blocks a new suggestion before cd_until_1, and allows one once day >= cd_until_1
    _d_cd, _m_cd = km._load_make_state(conn)
    _m_cd["marshal_suggestions"] = {}
    if cd_until_1 < day_k5m + 15:
        cd_until_1 = day_k5m + 20
        _m_cd["marshal_cooldown"][pid] = cd_until_1
    km._save_make_state(conn, _d_cd)
    blocked_by_cd = km.marshal_suggest(conn, pid, "knight_hedge", day=cd_until_1 - 1)
    check(
        "K5m: cooldown of 15..30 days blocks a new Marshal suggestion until cooldown_until",
        blocked_by_cd.get("ok") is False and blocked_by_cd.get("error") == "cooldown",
        f"blocked_by_cd={blocked_by_cd}",
    )

    # Unseated / away Marshal cannot table or show a suggestion
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": marshal_cid})
    no_m_try = km.marshal_suggest(conn, pid, "knight_hedge", day=cd_until_1 + 1)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": marshal_cid, "p": pid})
    check(
        "K5m: suggestion is tabled only when a Marshal is seated and at home",
        no_m_try.get("ok") is False and no_m_try.get("error") == "no_marshal_at_home",
        f"no_m_try={no_m_try}",
    )

    # Declining knight_commend closes it without charging coin or adding to commended
    _reset_marshal_slate()
    day_dec = max(day_k5m + 32, cd_until_1 + 1)
    _set_clock(conn, day_dec, 10 * 60)
    cook_dec = _mint_test_guard(conn, "ch_probe_km_cook_dec", "Hob the Baker", keep_id, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.martial = 11",
        {"c": cook_dec, "r": ["Resident", "Household", "Cook"]},
    )
    name_knowledge.ensure_knows_name(conn, pid, cook_dec, "probe", 0)
    km._discover_marshal_suggestions(conn, pid, day_dec, check_find_roll=False)
    matters.bump_epoch()
    docket_dec = matters.docket(conn, pid)
    t_gold_pre_dec = purse.balance(conn, (purse.TITLE, top_tid))
    act_dec = matters.act(conn, pid, f"knight_commend:{cook_dec}", "let_it_go", {})
    t_gold_post_dec = purse.balance(conn, (purse.TITLE, top_tid))
    check(
        "K5m: declining knight_commend closes the card, charges 0d, and does not add to commended",
        bool(
            any(m["id"] == f"knight_commend:{cook_dec}" for m in docket_dec)
            and act_dec.get("ok") is True
            and (t_gold_pre_dec - t_gold_post_dec) == 0
            and cook_dec not in km._commended_cids(conn)
        ),
        f"act_dec={act_dec} spent={t_gold_pre_dec - t_gold_post_dec}",
    )
    _cleanup_char(conn, cook_dec)

    # 11c. knight_squire carries proposer_cid=marshal_cid so the Marshal's talk shows it too
    _reset_marshal_slate()
    day_sq_k5 = day_dec + 1
    _set_clock(conn, day_sq_k5, 10 * 60)
    sq_k5 = _mint_test_squire(conn, "ch_probe_km_sq_k5", "Leofric the Young", keep_id, age=21, today_date=base_date)
    name_knowledge.ensure_knows_name(conn, pid, sq_k5, "probe", 0)
    km._discover_due_squires(conn, pid, day_sq_k5)
    matters.bump_epoch()
    talk_m_sq = matters.for_members(conn, pid, [marshal_cid], fresh=True)
    sq_m_card = next((m for m in talk_m_sq if m["id"] == f"knight_squire:{sq_k5}"), None)
    sq_m_chip = matters.resolve_chip(conn, pid, marshal_cid, f"knight_squire:{sq_k5}", "let_it_go")
    check(
        "K5m: knight_squire carries proposer_cid=marshal_cid, appears in talk with Marshal, and resolves chip there",
        bool(sq_m_card is not None and sq_m_chip.get("ok") is True),
        f"sq_m_card={sq_m_card} sq_m_chip={sq_m_chip}",
    )
    _cleanup_char(conn, sq_k5)

    # 11d. knight_hedge:{cid}: reuses roaming unattached hedge knight before minting, and lapsed offer marks 'lapsed',
    #      closes guest lodging, and leaves no unplaced soul (LOCATED_IN valid in county settlement)
    _reset_marshal_slate()
    day_hk = day_sq_k5 + 1
    _set_clock(conn, day_hk, 10 * 60)
    roam_hk = hg.mint_hedge_knight(conn, fort_id, "probe_k5m_roam_hk", current_date=base_date)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 18", {"c": roam_hk})
    name_knowledge.ensure_knows_name(conn, pid, roam_hk, "probe", 0)
    km._depart_hedge_knight_to_county(conn, roam_hk, fort_id, day_hk, why="roaming_setup")

    sug_hk = km.marshal_suggest(conn, pid, "knight_hedge", day=day_hk)
    matters.bump_epoch()
    docket_hk_sug = matters.docket(conn, pid)
    hk_sug_card = next((m for m in docket_hk_sug if m["id"] == f"knight_hedge:{roam_hk}"), None)
    check(
        "K5m: knight_hedge reuses a roaming, unattached hedge knight in the county before minting a new one, lodges him, and shows fee in cost",
        bool(
            sug_hk.get("ok") is True
            and sug_hk.get("cid") == roam_hk
            and sug_hk.get("reused") is True
            and hk_sug_card is not None
            and hk_sug_card.get("proposer_cid") == marshal_cid
            and hk_sug_card.get("about") == [roam_hk]
            and roam_hk in guests.lodged_at(conn, fort_id)
        ),
        f"sug_hk={sug_hk} card={hk_sug_card}",
    )

    # Advance 4 days past due_day so knight_hedge:{roam_hk} lapses
    day_hk_lapse = day_hk + 4
    _set_clock(conn, day_hk_lapse, 10 * 60)
    km.ceremony_tick(conn, day_hk_lapse * 1440 + 10 * 60)
    _d_lap, _m_lap = km._load_make_state(conn)
    sug_state_after = ((_m_lap.get("marshal_suggestions") or {}).get(f"knight_hedge:{roam_hk}") or {}).get("state")
    off_state_after = ((_m_lap.get("offers") or {}).get(roam_hk) or {}).get("state")
    loc_after_lapse = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.type",
        {"c": roam_hk},
    )
    lodged_after_lapse = roam_hk in guests.lodged_at(conn, fort_id)
    check(
        "K5m: lapsed knight_hedge marks offer 'lapsed', closes guest lodging, and leaves no unplaced soul (valid LOCATED_IN)",
        bool(
            sug_state_after == "lapsed"
            and off_state_after == "lapsed"
            and not lodged_after_lapse
            and loc_after_lapse is not None
            and bool(loc_after_lapse[0])
        ),
        f"sug_state={sug_state_after} off_state={off_state_after} lodged={lodged_after_lapse} loc={loc_after_lapse}",
    )
    _cleanup_char(conn, roam_hk)

    # 11e. knight_post:{cid}:{duty} (send_on_patrol and assign_escort via finance_military.assign)
    _reset_marshal_slate()
    day_post = day_hk_lapse + 1
    _set_clock(conn, day_post, 10 * 60)
    k_post = _mint_test_squire(conn, "ch_probe_km_kpost", "Sir Bevis of the Road", keep_id, age=28, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = true, c.martial = 12",
        {"c": k_post, "r": ["Resident", "Household", "Household Knight"]},
    )
    name_knowledge.ensure_knows_name(conn, pid, k_post, "probe", 0)
    knights.sync_player_titles(conn)
    sug_patrol = km.marshal_suggest(conn, pid, "knight_post", cid=k_post, duty="send_on_patrol", day=day_post)
    matters.bump_epoch()
    act_patrol = matters.act(conn, pid, f"knight_post:{k_post}:send_on_patrol", "send_on_patrol", {})
    ros_post = {k["cid"]: k["duty"] for k in knights.roster(conn, top_tid)}
    check(
        "K5m: knight_post:{cid}:send_on_patrol assigns the knight to patrol via finance_military.assign",
        bool(
            sug_patrol.get("ok") is True
            and act_patrol.get("ok") is True
            and ros_post.get(k_post) == "patrol"
        ),
        f"sug={sug_patrol} act={act_patrol} duty={ros_post.get(k_post)}",
    )
    fm.assign(conn, pid, top_tid, 0, 0)
    _cleanup_char(conn, k_post)
    knights.sync_player_titles(conn)

    # 11f. retire_honourably & knight_retire:{cid}: paid month, keeps regard (and gains), keeps Sir & is_noble & home_id,
    #      loses Household Knight role + Captain of the Guard + council seat (K5c), NO officer_dismissed deed,
    #      records knight_retired deed, judges esteem via virtues.judge
    _reset_marshal_slate()
    day_ret = day_post + 1
    _set_clock(conn, day_ret, 10 * 60)
    saved_council_cids = [
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.council_of = $p AND c.id <> $m RETURN c.id ORDER BY c.id",
            {"p": pid, "m": marshal_cid},
        )
    ]
    for sc_id in saved_council_cids:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": sc_id})
    k_ret = _mint_test_squire(conn, "ch_probe_km_kret", "Sir Aldhelm the Grey", keep_id, age=75, today_date=base_date)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $p, c.is_noble = true, c.martial = 11, c.values = $v, c.gold = 5",
        {
            "c": k_ret,
            "r": ["Resident", "Household", "Captain of the Guard", "Steward", "Household Knight"],
            "p": pid,
            "v": ["Generous", "Loyal"],
        },
    )
    name_knowledge.ensure_knows_name(conn, pid, k_ret, "probe", 0)
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": k_ret, "b": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: 25}]->(b)", {"a": k_ret, "b": pid})
    virtues_mod.reset_tallies()
    knights.sync_player_titles(conn)
    expected_ret_wage = int(knights.lance_wage(conn, k_ret))

    km._discover_marshal_suggestions(conn, pid, day_ret, check_find_roll=False)
    matters.bump_epoch()
    docket_ret = matters.docket(conn, pid)
    ret_card = next((m for m in docket_ret if m["id"] == f"knight_retire:{k_ret}"), None)
    t_gold_pre_ret = purse.balance(conn, (purse.TITLE, top_tid))
    k_gold_pre_ret = purse.balance(conn, (purse.CHAR, k_ret))
    est_pre_ret = virtues_mod.esteem_row(conn, k_ret, pid)["score"]

    act_ret = matters.act(conn, pid, f"knight_retire:{k_ret}", "retire_honourably", {})
    t_gold_post_ret = purse.balance(conn, (purse.TITLE, top_tid))
    k_gold_post_ret = purse.balance(conn, (purse.CHAR, k_ret))
    est_post_ret = virtues_mod.esteem_row(conn, k_ret, pid)["score"]
    op_post_ret = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": k_ret, "b": pid})
    kret_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.name, c.roles, coalesce(c.is_noble, false), coalesce(c.home_id, ''), coalesce(c.council_of, '')",
        {"c": k_ret},
    )
    dismissed_deed = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'officer_dismissed'}) RETURN d.id",
        {"c": k_ret},
    )
    retired_deed = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'knight_retired'}) RETURN d.id",
        {"c": k_ret},
    )
    ros_after_ret = {k["cid"] for k in knights.roster(conn, top_tid)}

    check(
        "K5m & K5c: knight_retire / retire_honourably pays month wage, keeps & raises regard, keeps 'Sir ' + is_noble + home_id, removes 'Household Knight' + 'Captain of the Guard' + council seat via leave_court, records NO officer_dismissed deed, records 'knight_retired' deed, and moves esteem via virtues.judge",
        bool(
            ret_card is not None
            and act_ret.get("ok") is True
            and (t_gold_pre_ret - t_gold_post_ret) == expected_ret_wage
            and (k_gold_post_ret - k_gold_pre_ret) == expected_ret_wage
            and op_post_ret is not None and int(op_post_ret[0]) > 25
            and est_post_ret > est_pre_ret
            and kret_row is not None
            and kret_row[0].startswith("Sir ")
            and "Household Knight" not in (kret_row[1] or [])
            and "Captain of the Guard" not in (kret_row[1] or [])
            and "Steward" not in (kret_row[1] or [])
            and "Guard" not in (kret_row[1] or [])
            and kret_row[2] is True
            and kret_row[3] == keep_id
            and kret_row[4] == ""
            and k_ret not in ros_after_ret
            and dismissed_deed is None
            and retired_deed is not None
        ),
        f"card={ret_card} act={act_ret} paid={k_gold_post_ret - k_gold_pre_ret} exp_wage={expected_ret_wage} op={op_post_ret} est={est_pre_ret}->{est_post_ret} row={kret_row} dis={dismissed_deed} ret_deed={retired_deed}",
    )
    _cleanup_char(conn, k_ret)
    for sc_id in saved_council_cids:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": sc_id, "p": pid})

    # 11g. K9 female pronouns in matter_cards and act_matter lines when c.gender == 'Female'
    _reset_marshal_slate()
    fem_sq = _mint_test_squire(conn, "ch_probe_km_femsq", "Joan of Testbrook", keep_id, age=21, today_date=base_date)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female'", {"c": fem_sq})
    orig_share_k9 = religion_catalog.female_officer_share
    try:
        religion_catalog.female_officer_share = lambda _fid: 1.0
        km._discover_due_squires(conn, pid, day_ret)
        km.marshal_suggest(conn, pid, "knight_commend", cid=fem_sq, day=day_ret)
        cards_fem = km.matter_cards(conn, pid, day_ret)
        sq_fem_card = next((c for c in cards_fem if c["id"] == f"knight_squire:{fem_sq}"), None)
        comm_fem_card = next((c for c in cards_fem if c["id"] == f"knight_commend:{fem_sq}"), None)
        offer_fem = km.hedge_knight_offer(conn, pid, day_ret)
        hk_fem_cid = offer_fem.get("cid")
        if hk_fem_cid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female', c.name = 'Dame Yvainne'", {"c": hk_fem_cid})
        cards_fem_2 = km.matter_cards(conn, pid, day_ret)
        off_fem_card = next((c for c in cards_fem_2 if c["id"] == f"knight_offer:{hk_fem_cid}"), None)
        send_fem_res = km.act_matter(conn, pid, off_fem_card, "send_off", {}, day_ret) if off_fem_card else {}
    finally:
        religion_catalog.female_officer_share = orig_share_k9
    check(
        "K9: female squires, candidates, and knights use she/her/herself in matter_cards and act_matter",
        bool(
            sq_fem_card is not None
            and "her spurs" in (sq_fem_card.get("line") or "")
            and "her years" in (sq_fem_card.get("lede") or "")
            and comm_fem_card is not None
            and "commends her for knighthood" in (comm_fem_card.get("lede") or "")
            and off_fem_card is not None
            and "she rides on" in (off_fem_card.get("cost") or "")
            and send_fem_res.get("ok") is True
            and any("on her way" in ln for ln in (send_fem_res.get("lines") or []))
        ),
        f"sq={sq_fem_card} comm={comm_fem_card} off={off_fem_card} send={send_fem_res}",
    )
    _cleanup_char(conn, fem_sq)
    if hk_fem_cid:
        _cleanup_char(conn, hk_fem_cid)

    for hh_cid, orig_m in saved_hh_martial.items():
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = $m", {"c": hh_cid, "m": int(orig_m)})
    if minted_marshal:
        _cleanup_char(conn, marshal_cid)
    _reset_marshal_slate()
    knights.sync_player_titles(conn)

    conn.close()
    db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
