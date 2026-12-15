"""
town_circle_probe.py — probe for the seat county's officer circle (db/reeves.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_circle_probe

Checks:
  C1. `seat_circle` begins with the head of the seat settlement, then the
      sheriff; lists every Settlement and Village of the seat county exactly
      once; holds no soul of another county;
  C2. `queue_seat_circle` calls the recorder once per placeholder of the
      circle, in the same order, each with rank == idle_engine.ENRICH_RANK_TOWN,
      and not at all for a soul made non-placeholder on the copy;
  C3. after `council_knows_circle`: each council member has a KNOWS_NAME edge
      to each circle soul; NO HAS_MET edge exists between the lord (or any
      council member) and a circle soul that did not exist before; a second
      call returns 0;
  C4. the KNOWS_NAME edges survive `name_knowledge.repair_placeholder_leak(conn)`
      (call it and re-count);
  C5. with a player id that does not exist, all three functions return an
      empty list / 0 and do not raise.
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import ages  # noqa: E402
from db import calendar_view  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import idle_engine  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import reeves  # noqa: E402
from db import schema  # noqa: E402
from db import shire_session as ss  # noqa: E402
from db import world_paths  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _is_adult(dob, today):
    if dob is None:
        return True
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    age = (
        today.year
        - dob.year
        - ((today.month, today.day) < (dob.month, dob.day))
    )
    return not ages.is_minor(age)


def _soul_county(conn, cid):
    loc = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    if not loc:
        return None
    return clergy_gen._county_above(conn, loc[0])


def run_probe(conn):
    schema.ensure_migrations(conn)
    name_knowledge.ensure_schema(conn)

    prow = _one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    pid = prow[0] if prow else None
    check("world has a Player character", bool(pid), str(pid))
    if not pid:
        return

    seat_info = calendar_view._seat(conn, pid)
    county_id = (seat_info or {}).get("county_id") or ""
    check("player's seat county resolved", bool(county_id), str(seat_info))
    if not county_id:
        return

    settlements = _rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id",
        {"id": county_id},
    )
    villages = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(v:LocationNode) "
            "WHERE v.type = 'Village' RETURN v.id ORDER BY v.id",
            {"id": county_id},
        )
    ]
    seat_sid = next(
        (sid for sid, blob in settlements if clergy_gen._blob(blob).get("seat")),
        settlements[0][0] if settlements else None,
    )
    other_sids = [sid for sid, _blob in settlements if sid != seat_sid]
    expected_places = ([seat_sid] if seat_sid else []) + other_sids + villages

    # C1. seat_circle order, completeness, and county boundary
    print("\nC1. seat_circle order, places, and county boundary")
    circle = reeves.seat_circle(conn, pid)
    circle_cids = [c for c, _o, _p in circle]
    seat_head = reeves.reeve_of(conn, seat_sid, create=False) if seat_sid else None
    sheriff_cid = ss.sheriff_of(conn, county_id, create=False)
    church_cid = clergy_gen.church_head_of(conn, county_id)

    check(
        "C1: seat_circle is non-empty and has no duplicate souls",
        bool(circle) and len(circle_cids) == len(set(circle_cids)),
        str(circle),
    )
    check(
        "C1: seat_circle begins with the head of the seat settlement, then the sheriff",
        len(circle) >= 2
        and circle[0][0] == seat_head
        and circle[0][2] == seat_sid
        and circle[1][0] == sheriff_cid
        and circle[1][2] == county_id,
        f"circle[:3]={circle[:3]} seat_head={seat_head} sheriff={sheriff_cid}",
    )
    if church_cid:
        check(
            "C1: church head is third when county has a church head",
            len(circle) >= 3
            and circle[2] == (church_cid, clergy_gen.HEAD_ROLE, county_id),
            f"circle[2]={circle[2] if len(circle) >= 3 else None} church_cid={church_cid}",
        )
    place_entries = [(c, o, p) for c, o, p in circle if p != county_id]
    got_places = [p for _c, _o, p in place_entries]
    bad_heads = [
        (c, p, reeves.reeve_of(conn, p, create=False))
        for c, _o, p in place_entries
        if c != reeves.reeve_of(conn, p, create=False)
    ]
    check(
        "C1: lists every Settlement and Village of the seat county in order, exactly once",
        got_places == expected_places
        and len(got_places) == len(set(got_places))
        and not bad_heads,
        f"got={got_places} expected={expected_places} bad_heads={bad_heads}",
    )
    foreign = [
        (c, o, p, _soul_county(conn, c))
        for c, o, p in circle
        if _soul_county(conn, c) != county_id
    ]
    check(
        "C1: holds no soul of another county",
        not foreign,
        str(foreign),
    )

    # C2. queue_seat_circle calls recorder once per placeholder in order at ENRICH_RANK_TOWN,
    #     and skips a soul made non-placeholder on the copy
    print("\nC2. queue_seat_circle enrichment ordering, rank, and non-placeholder skip")
    ph_map = {
        r[0]: bool(r[1])
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.is_placeholder, false)",
            {"ids": circle_cids},
        )
    }
    expected_ph = [c for c in circle_cids if ph_map.get(c, False)]
    orig_ph = dict(ph_map)
    staged_ph = []
    if not expected_ph and circle_cids:
        staged_ph = circle_cids[:min(2, len(circle_cids))]
        for cid in staged_ph:
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = true", {"id": cid})
            ph_map[cid] = True
        expected_ph = [c for c in circle_cids if ph_map.get(c, False)]
    calls = []
    orig_enqueue = idle_engine.enqueue_enrichment

    def _recorder(c_conn, cid, why="", rank=0):
        calls.append((cid, why, rank))
        return True

    try:
        idle_engine.enqueue_enrichment = _recorder
        try:
            n_queued = reeves.queue_seat_circle(conn, pid)
        finally:
            idle_engine.enqueue_enrichment = orig_enqueue

        check(
            "C2: queue_seat_circle calls recorder once per placeholder in circle order",
            n_queued == len(expected_ph)
            and [c for c, _w, _r in calls] == expected_ph,
            f"n_queued={n_queued} calls={calls} expected={expected_ph}",
        )
        check(
            "C2: every queued call uses rank == idle_engine.ENRICH_RANK_TOWN",
            bool(calls)
            and all(r == idle_engine.ENRICH_RANK_TOWN for _c, _w, r in calls),
            str(calls),
        )

        target_ph = expected_ph[0] if expected_ph else circle_cids[0]
        calls2 = []

        def _recorder2(c_conn, cid, why="", rank=0):
            calls2.append((cid, why, rank))
            return True

        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": target_ph},
        )
        idle_engine.enqueue_enrichment = _recorder2
        try:
            n_queued2 = reeves.queue_seat_circle(conn, pid)
        finally:
            idle_engine.enqueue_enrichment = orig_enqueue
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_placeholder = $ph",
                {"id": target_ph, "ph": bool(ph_map.get(target_ph, True))},
            )

        expected_ph2 = [c for c in expected_ph if c != target_ph]
        check(
            "C2: soul made non-placeholder on the copy is not queued at all",
            target_ph not in [c for c, _w, _r in calls2]
            and [c for c, _w, _r in calls2] == expected_ph2
            and n_queued2 == len(expected_ph2),
            f"target={target_ph} n_queued2={n_queued2} calls2={calls2}",
        )
    finally:
        for cid in staged_ph:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_placeholder = $ph",
                {"id": cid, "ph": bool(orig_ph.get(cid, False))},
            )

    # C3. council_knows_circle writes KNOWS_NAME from council + lord, never HAS_MET, idempotent
    print("\nC3. council_knows_circle KNOWS_NAME edges, no new HAS_MET, idempotence")
    today_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = (
        today_row[0]
        if today_row and today_row[0]
        else datetime.date(1066, 1, 1)
    )
    if isinstance(today, datetime.datetime):
        today = today.date()

    council_cids = [
        cid
        for cid, dob in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.council_of, '') = $p "
            "RETURN c.id, c.dob ORDER BY c.id",
            {"p": pid},
        )
        if cid != pid and _is_adult(dob, today)
    ]
    if not council_cids:
        mcid = "ch_town_circle_probe_councillor"
        insert_placeholder_char(
            conn,
            mcid,
            "Aldous Steward",
            generate_dob(42, today),
            "Male",
            roles=["Steward"],
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.council_of = $p",
            {"c": mcid, "p": pid},
        )
        council_cids = [mcid]

    knowers = [pid] + council_cids
    conn.execute(
        "MATCH (a:Character)-[r:KNOWS_NAME]->(b:Character) "
        "WHERE a.id IN $ks AND b.id IN $cs DELETE r",
        {"ks": knowers, "cs": circle_cids},
    )
    met_before = {
        (r[0], r[1])
        for r in _rows(
            conn,
            "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
            "WHERE (a.id IN $ks AND b.id IN $cs) "
            "OR (a.id IN $cs AND b.id IN $ks) "
            "RETURN a.id, b.id",
            {"ks": knowers, "cs": circle_cids},
        )
    }

    made1 = reeves.council_knows_circle(conn, pid)
    expected_pairs = {(k, c) for k in knowers for c in circle_cids if k != c}
    got_pairs = {
        (r[0], r[1])
        for r in _rows(
            conn,
            "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
            "WHERE a.id IN $ks AND b.id IN $cs RETURN a.id, b.id",
            {"ks": knowers, "cs": circle_cids},
        )
    }
    met_after = {
        (r[0], r[1])
        for r in _rows(
            conn,
            "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
            "WHERE (a.id IN $ks AND b.id IN $cs) "
            "OR (a.id IN $cs AND b.id IN $ks) "
            "RETURN a.id, b.id",
            {"ks": knowers, "cs": circle_cids},
        )
    }
    made2 = reeves.council_knows_circle(conn, pid)

    check(
        "C3: each council member and the lord has a KNOWS_NAME edge to each circle soul",
        made1 == len(expected_pairs) and got_pairs == expected_pairs,
        f"made1={made1} expected={len(expected_pairs)} missing={expected_pairs - got_pairs}",
    )
    check(
        "C3: NO new HAS_MET edge exists between the lord or any council member and a circle soul",
        met_after == met_before,
        f"new_met={met_after - met_before}",
    )
    check(
        "C3: a second call to council_knows_circle returns 0",
        made2 == 0,
        f"made2={made2}",
    )

    # C4. KNOWS_NAME edges survive name_knowledge.repair_placeholder_leak(conn)
    print("\nC4. KNOWS_NAME edges survive repair_placeholder_leak")
    name_knowledge.repair_placeholder_leak(conn)
    after_repair_pairs = {
        (r[0], r[1])
        for r in _rows(
            conn,
            "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
            "WHERE a.id IN $ks AND b.id IN $cs RETURN a.id, b.id",
            {"ks": knowers, "cs": circle_cids},
        )
    }
    check(
        "C4: all KNOWS_NAME edges survive name_knowledge.repair_placeholder_leak(conn)",
        after_repair_pairs == expected_pairs,
        f"before={len(expected_pairs)} after={len(after_repair_pairs)}",
    )

    # C5. non-existent player id returns empty list / 0 and does not raise
    print("\nC5. non-existent player id returns empty list / 0 without raising")
    bogus = "ch_nonexistent_player_probe"
    c5_circle = reeves.seat_circle(conn, bogus)
    c5_queue = reeves.queue_seat_circle(conn, bogus)
    c5_knows = reeves.council_knows_circle(conn, bogus)
    check(
        "C5: seat_circle, queue_seat_circle, council_knows_circle return [] / 0 / 0 for missing player",
        c5_circle == [] and c5_queue == 0 and c5_knows == 0,
        f"circle={c5_circle} queue={c5_queue} knows={c5_knows}",
    )


def main():
    print("=== town circle probe ===")
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
