"""
seat_cast_probe.py — probe for the seat town's notables (db/reeves.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe seat_cast_probe

Checks:
  SC1. `seat_settlement` returns a Settlement of the lord's seat county and
       `seat_circle`'s first entry is that settlement's head (behaviour unchanged);
  SC2. `town_cast(conn, sid, limit=4)` is exactly the first entries of
       `town_notables(conn, sid, 12)`;
  SC3. `town_notables`: no duplicate cid, at most 12, every soul alive, every
       soul anchored (LOCATED_IN) in a Structure or Room under that settlement,
       the head first;
  SC4. `first_families`: at most 3, each an adult (18+), each the ELDEST living
       adult of his house, the houses are the largest Residential ones that have
       an adult, none is the place's head;
  SC5. `queue_town_notables` returns > 0 the first time when unwritten notables
       exist, and after it every notable has a KNOWS_NAME edge FROM the lord
       (and from one council member if the world has one); no HAS_MET edge was
       created by the call (count before and after);
  SC6. a second `queue_town_notables` returns 0 and adds no edge; after
       `reset_notables_memo()` it still returns 0;
  SC7. the call created no Character and moved nobody: Character count and the
       notables' LOCATED_IN edges are the same before and after;
  SC8. `council_knows_circle(conn, player_id)` still returns what it did before
       your edit for a fresh copy (call it twice: the second call writes nothing
       new).
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print(
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import ages  # noqa: E402
from db import calendar_view  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import generate_on_demand  # noqa: E402
from db import idle_engine  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import reeves  # noqa: E402
from db import schema  # noqa: E402
from db import titles  # noqa: E402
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


def _today(conn):
    row = _one(
        conn,
        "MATCH (g:GameState) RETURN g.current_date ORDER BY g.current_date LIMIT 1",
    )
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if isinstance(d, datetime.datetime):
        d = d.date()
    return d if isinstance(d, datetime.date) else datetime.date(1066, 1, 1)


def _age_years(dob, today):
    if dob is None:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if not isinstance(dob, datetime.date):
        return None
    return (
        today.year
        - dob.year
        - ((today.month, today.day) < (dob.month, dob.day))
    )


def _is_council_adult(dob, today):
    if dob is None:
        return True
    age = _age_years(dob, today)
    return not ages.is_minor(age)


def _anchored_in_structure_or_room_under(conn, cid, settlement_id):
    """True when `cid` is LOCATED_IN a Structure or Room contained under
    `settlement_id`."""
    loc = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    if not loc:
        return False
    cur_id, cur_type = loc[0], loc[1]
    if cur_type not in ("Structure", "Room"):
        return False
    cur = cur_id
    for _ in range(6):
        if not cur:
            return False
        if cur == settlement_id:
            return True
        up = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        cur = up[0] if up else None
    return False


def _house_adults(conn, bid, today):
    """`(adults, residents)` for living residents in Structure `bid` or a Room it CONTAINS:
    `adults` is sorted `(-age, cid)` for age >= 18; `residents` is the set of all living cids."""
    seen = set()
    adults = []
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.dob ORDER BY c.id",
        "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.dob ORDER BY c.id",
    ):
        for cid, dob in _rows(conn, q, {"id": bid}):
            if not cid or cid in seen:
                continue
            seen.add(cid)
            age = _age_years(dob, today)
            if age is not None and age >= 18:
                adults.append((-age, cid))
    adults.sort()
    return adults, seen


def run_probe(conn):
    schema.ensure_migrations(conn)
    name_knowledge.ensure_schema(conn)

    prow = _one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    pid = prow[0] if prow else None
    if not pid:
        check("SC1: world has a Player character", False, str(prow))
        return

    county_id = (calendar_view._seat(conn, pid) or {}).get("county_id") or ""
    if not county_id:
        _tid, loc_id = titles.primary_seat(conn, pid)
        county_id = loc_id or ""

    seat_sid = reeves.seat_settlement(conn, pid)
    reeves.reeve_of(conn, seat_sid, create=True)
    reeves.seat_stamped(conn, seat_sid)

    # Ensure working buildings in seat_sid have their keepers and titles.
    for _ in range(25):
        res_ekat = generate_on_demand.ensure_keepers_and_titles(
            conn, seat_sid, budget=40
        )
        if not res_ekat or (
            int(res_ekat.get("staffed", 0)) == 0
            and int(res_ekat.get("titled", 0)) == 0
        ):
            break

    # SC1. seat_settlement returns a Settlement of the lord's seat county and
    #      seat_circle's first entry is that settlement's head (behaviour unchanged)
    print("\nSC1. seat_settlement and seat_circle head")
    seat_row = _one(
        conn,
        "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(s:LocationNode {id: $sid}) "
        "WHERE s.type = 'Settlement' RETURN s.id",
        {"co": county_id, "sid": seat_sid or ""},
    )
    circle = reeves.seat_circle(conn, pid)
    seat_head = reeves.reeve_of(conn, seat_sid, create=False) if seat_sid else None
    check(
        "SC1: seat_settlement returns a Settlement of the lord's seat county and seat_circle's first entry is its head",
        bool(seat_sid)
        and bool(seat_row)
        and bool(circle)
        and circle[0] == (seat_head, reeves.style_of(conn, seat_sid), seat_sid)
        and reeves.seat_settlement(conn, "ch_nonexistent_player_sc1") is None,
        f"seat_sid={seat_sid} seat_row={seat_row} first={circle[0] if circle else None} head={seat_head}",
    )

    # SC2. town_cast(conn, sid, limit=4) is exactly the first entries of town_notables(conn, sid, 12)
    print("\nSC2. town_cast is prefix of town_notables")
    tc = reeves.town_cast(conn, seat_sid, limit=4)
    tn = reeves.town_notables(conn, seat_sid, 12)
    check(
        "SC2: town_cast(conn, sid, limit=4) is exactly the first entries of town_notables(conn, sid, 12)",
        bool(tc) and tn[: len(tc)] == tc,
        f"tc={tc} tn_prefix={tn[:len(tc)]}",
    )

    # SC3. town_notables: no duplicate cid, at most 12, every soul alive, every soul
    #      anchored (LOCATED_IN) in a Structure or Room under that settlement, the head first
    print("\nSC3. town_notables invariants")
    tn_cids = [c for c, _w, _p in tn]
    all_alive = all(clergy_gen._alive(conn, c) for c in tn_cids)
    unanchored = [
        c
        for c in tn_cids
        if not _anchored_in_structure_or_room_under(conn, c, seat_sid)
    ]
    check(
        "SC3: town_notables has no duplicate cid, at most 12, all alive, all anchored in a Structure or Room under seat_sid, head first",
        bool(tn)
        and len(tn) <= 12
        and len(tn_cids) == len(set(tn_cids))
        and all_alive
        and not unanchored
        and tn[0][0] == seat_head
        and tn[0][2] == seat_sid,
        f"len={len(tn)} dup={len(tn_cids) - len(set(tn_cids))} alive={all_alive} unanchored={unanchored} first={tn[0] if tn else None}",
    )

    # SC4. first_families: at most 3, each an adult (18+), each the ELDEST living
    #      adult of his house, the houses are the largest Residential ones that have
    #      an adult, none is the place's head
    print("\nSC4. first_families invariants")
    today = _today(conn)
    ff = reeves.first_families(conn, seat_sid, limit=3)
    res_ranked = []
    for bid, w, h, blob in _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, coalesce(b.width, 0.0), coalesce(b.height, 0.0), b.blob "
        "ORDER BY b.id",
        {"id": seat_sid},
    ):
        if clergy_gen._blob(blob).get("charter_category") != "Residential":
            continue
        area = float(w or 0.0) * float(h or 0.0)
        res_ranked.append((-area, bid))
    res_ranked.sort()

    expected_ff = []
    seen_ff = set()
    for _neg_area, bid in res_ranked:
        if len(expected_ff) >= 3:
            break
        adults, residents = _house_adults(conn, bid, today)
        if not adults:
            continue
        eldest_cid = adults[0][1]
        # b9b17580: first_families skips the house the place's head lives in, whoever is eldest there.
        if eldest_cid == seat_head or eldest_cid in seen_ff or (seat_head and seat_head in residents):
            continue
        seen_ff.add(eldest_cid)
        expected_ff.append((eldest_cid, "Householder", bid))

    ff_adults_ok = True
    for cid, what, bid in ff:
        adults, residents = _house_adults(conn, bid, today)
        if (
            not adults
            or adults[0][1] != cid
            or (-adults[0][0]) < 18
            or cid == seat_head
            or (seat_head and seat_head in residents)
            or what != "Householder"
        ):
            ff_adults_ok = False

    check(
        "SC4: first_families has at most 3, each 18+ and eldest living adult of his house, largest Residential houses with an adult, none is place head",
        bool(ff)
        and len(ff) <= 3
        and ff_adults_ok
        and ff == expected_ff,
        f"ff={ff} expected={expected_ff} adults_ok={ff_adults_ok}",
    )

    # Prepare council list and baseline state for SC5, SC6, SC7.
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
        if cid != pid and _is_council_adult(dob, today)
    ]
    knowers = [pid] + council_cids

    # Clear any boot KNOWS_NAME edges to tn_cids so SC5 tests fresh edge creation.
    conn.execute(
        "MATCH (a:Character)-[r:KNOWS_NAME]->(b:Character) "
        "WHERE a.id IN $ks AND b.id IN $cs DELETE r",
        {"ks": knowers, "cs": tn_cids},
    )

    ph_map = {
        r[0]: bool(r[1])
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
            {"ids": tn_cids},
        )
        if not bool(r[2])
    }
    expected_unwritten = [c for c in tn_cids if ph_map.get(c, False)]

    char_count_before = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    loc_edges_before = _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id, l.id",
        {"ids": tn_cids},
    )
    met_count_before = _one(
        conn, "MATCH (:Character)-[:HAS_MET]->(:Character) RETURN count(*)"
    )[0]

    calls = []
    added_inflight = set()
    orig_enqueue = idle_engine.enqueue_enrichment
    prev_inflight = set(idle_engine._ENRICH_INFLIGHT)
    idle_engine._ENRICH_INFLIGHT.difference_update(tn_cids)

    def _recorder(c_conn, cid, why="", rank=0):
        calls.append((cid, why, rank))
        if not cid or cid in idle_engine._ENRICH_INFLIGHT:
            return False
        idle_engine._ENRICH_INFLIGHT.add(cid)
        added_inflight.add(cid)
        return True

    reeves.reset_notables_memo()
    idle_engine.enqueue_enrichment = _recorder
    try:
        # SC5. queue_town_notables returns > 0 the first time when unwritten notables
        #      exist, and after it every notable has a KNOWS_NAME edge FROM the lord
        #      (and from one council member if the world has one); no HAS_MET edge
        #      was created by the call (count before and after)
        print("\nSC5. queue_town_notables first call, KNOWS_NAME edges, no HAS_MET")
        n1 = reeves.queue_town_notables(conn, pid, seat_sid)
        met_count_after = _one(
            conn, "MATCH (:Character)-[:HAS_MET]->(:Character) RETURN count(*)"
        )[0]
        lord_known = {
            r[0]
            for r in _rows(
                conn,
                "MATCH (a:Character {id: $p})-[:KNOWS_NAME]->(b:Character) "
                "WHERE b.id IN $cs RETURN b.id",
                {"p": pid, "cs": tn_cids},
            )
        }
        councillor_ok = True
        if council_cids:
            c0 = council_cids[0]
            c0_known = {
                r[0]
                for r in _rows(
                    conn,
                    "MATCH (a:Character {id: $c})-[:KNOWS_NAME]->(b:Character) "
                    "WHERE b.id IN $cs RETURN b.id",
                    {"c": c0, "cs": tn_cids},
                )
            }
            councillor_ok = c0_known == {c for c in tn_cids if c != c0}
        ranks_ok = all(r == idle_engine.ENRICH_RANK_TOWN for _c, _w, r in calls)

        check(
            "SC5: queue_town_notables returns > 0 first time, lord (and council member) has KNOWS_NAME to every notable, no HAS_MET created",
            n1 > 0
            and n1 == len(expected_unwritten)
            and ranks_ok
            and lord_known == {c for c in tn_cids if c != pid}
            and councillor_ok
            and met_count_after == met_count_before,
            f"n1={n1} expected={len(expected_unwritten)} ranks_ok={ranks_ok} lord_known={len(lord_known)}/{len(tn_cids)} councillor_ok={councillor_ok} met={met_count_before}->{met_count_after}",
        )

        # SC6. a second queue_town_notables returns 0 and adds no edge; after
        #      reset_notables_memo() it still returns 0
        print("\nSC6. queue_town_notables idempotence and reset_notables_memo")
        knows_count_1 = _one(
            conn, "MATCH (:Character)-[:KNOWS_NAME]->(:Character) RETURN count(*)"
        )[0]
        calls_len_1 = len(calls)
        n2 = reeves.queue_town_notables(conn, pid, seat_sid)
        knows_count_2 = _one(
            conn, "MATCH (:Character)-[:KNOWS_NAME]->(:Character) RETURN count(*)"
        )[0]
        calls_len_2 = len(calls)

        reeves.reset_notables_memo()
        n3 = reeves.queue_town_notables(conn, pid, seat_sid)
        knows_count_3 = _one(
            conn, "MATCH (:Character)-[:KNOWS_NAME]->(:Character) RETURN count(*)"
        )[0]

        check(
            "SC6: second queue_town_notables returns 0 and adds no edge; after reset_notables_memo() it still returns 0",
            n2 == 0
            and knows_count_2 == knows_count_1
            and calls_len_2 == calls_len_1
            and n3 == 0
            and knows_count_3 == knows_count_1,
            f"n2={n2} n3={n3} knows={knows_count_1}/{knows_count_2}/{knows_count_3} calls={calls_len_1}->{calls_len_2}",
        )

        # SC7. the call created no Character and moved nobody: Character count and
        #      the notables' LOCATED_IN edges are the same before and after
        print("\nSC7. no Character created and nobody moved")
        char_count_after = _one(conn, "MATCH (c:Character) RETURN count(c)")[0]
        loc_edges_after = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id, l.id",
            {"ids": tn_cids},
        )
        check(
            "SC7: Character count and notables' LOCATED_IN edges are unchanged before and after",
            char_count_after == char_count_before
            and loc_edges_after == loc_edges_before,
            f"chars={char_count_before}->{char_count_after} loc_same={loc_edges_after == loc_edges_before}",
        )
    finally:
        idle_engine.enqueue_enrichment = orig_enqueue
        idle_engine._ENRICH_INFLIGHT.clear()
        idle_engine._ENRICH_INFLIGHT.update(prev_inflight)

    # SC8. council_knows_circle(conn, player_id) still returns what it did before
    #      your edit for a fresh copy (call it twice: the second call writes nothing new)
    print("\nSC8. council_knows_circle on a fresh copy")
    circle_cids = [c for c, _o, _p in reeves.seat_circle(conn, pid)]
    conn.execute(
        "MATCH (a:Character)-[r:KNOWS_NAME]->(b:Character) "
        "WHERE a.id IN $ks AND b.id IN $cs DELETE r",
        {"ks": knowers, "cs": circle_cids},
    )
    expected_circle_pairs = {
        (k, c) for k in knowers for c in circle_cids if k != c
    }
    made_c1 = reeves.council_knows_circle(conn, pid)
    made_c2 = reeves.council_knows_circle(conn, pid)
    got_circle_pairs = {
        (r[0], r[1])
        for r in _rows(
            conn,
            "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
            "WHERE a.id IN $ks AND b.id IN $cs RETURN a.id, b.id",
            {"ks": knowers, "cs": circle_cids},
        )
    }
    check(
        "SC8: council_knows_circle returns expected count on a fresh copy and 0 on a second call",
        made_c1 == len(expected_circle_pairs)
        and got_circle_pairs == expected_circle_pairs
        and made_c2 == 0,
        f"made_c1={made_c1} expected={len(expected_circle_pairs)} made_c2={made_c2}",
    )


def main():
    print("=== seat cast probe ===")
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
