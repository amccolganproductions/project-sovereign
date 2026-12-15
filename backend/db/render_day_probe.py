"""
render_day_probe.py — probe for Render Day at the Keep (db/render_day.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe render_day_probe

Checks:
  RD1. on account day at 07:30 nothing is placed and no record exists;
  RD2. at 08:00 `on_tick` returns every cast soul under "in", each one's live
       location is the hall (send_to places directly when off-stage), the
       record holds each with his prior location, and `away_cids` returns them;
  RD3. at 12:00 a second `on_tick` moves nobody already in the hall and does
       not rewrite the prior locations in the record;
  RD4. a "load" at 12:30: delete the cast's keys from `locations` and reset
       the module memo; the next `on_tick` puts them back in the hall with the
       record's prior locations unchanged;
  RD5. at 17:00 everyone goes home: none is listed in a room of the keep, the
       record is cleared, and `away_cids` is empty;
  RD6. a stale record (day = yesterday) on an ordinary day is cleared by the
       first `on_tick` and its souls are no longer listed in the keep;
  RD7. an ordinary day with no record: `on_tick` returns empty lists and reads
       the finance state at most once across ten ticks of the same day;
  RD8. a cast soul who is dead is not placed;
  RD9. no LOCATED_IN edge of any cast soul changed across the whole run.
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
from db import finance_engine as fe  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import reeves  # noqa: E402
from db import render_day  # noqa: E402
from db import render_ride  # noqa: E402
from db import schema  # noqa: E402
from db import word  # noqa: E402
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


def _located_in_map(conn, cids):
    return {
        cid: [
            r[0]
            for r in _rows(
                conn,
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id",
                {"id": cid},
            )
        ]
        for cid in cids
    }


def run_probe(conn):
    schema.ensure_migrations(conn)
    fe.ensure_schema(conn)
    je.ensure_schema(conn)
    reeves.ensure_reeves(conn)

    pid = ms._player_id(conn)
    fort_id = word.seat_of(conn, pid) if pid else None
    hall_pair = ms.moot_room(conn, fort_id) if fort_id else None
    hall = hall_pair[0] if hall_pair else None

    county = render_ride.seat_county(conn, pid) if pid else ""
    if not county and fort_id:
        county = je.county_of(conn, fort_id)

    place_rows = []
    if county:
        place_rows = _rows(
            conn,
            "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.name ORDER BY s.id",
            {"c": county},
        )
    if len(place_rows) < 2:
        place_rows = _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.name ORDER BY s.id",
        )

    cast_places = []
    for sid, sname in place_rows[:3]:
        cid = reeves.reeve_of(conn, sid, create=True)
        if cid:
            cast_places.append((sid, sname or sid, reeves.style_of(conn, sid), cid))

    cast_cids = [cid for _sid, _sn, _st, cid in cast_places]
    cast_sids = [sid for sid, _sn, _st, _cid in cast_places]
    if not (pid and fort_id and hall and len(cast_cids) >= 2):
        check(
            "RD0: world has player, seat fort, hall and >= 2 reeves",
            False,
            f"pid={pid} fort={fort_id} hall={hall} cast={cast_places}",
        )
        return

    before_edges = _located_in_map(conn, cast_cids)

    acct_date = datetime.date(1066, 2, 1)
    acct_day = acct_date.toordinal()
    mkey = "1066-02"

    fstate = fe._load_state(conn)
    fstate["render_rides"] = {
        "mkey": mkey,
        "county": county or "county_probe",
        "day": int(acct_day),
        "towns": {
            sid: {
                "name": sname,
                "style": style,
                "head": cid,
                "share_d": 240,
                "robbed_d": 0,
                "skim_d": 0,
                "delivered_d": 240,
                "outlaw": "",
            }
            for sid, sname, style, cid in cast_places
        },
    }
    fe._save_state(conn, fstate)

    jstate = je._load_state(conn)
    jstate.pop(render_day.RENDER_DAY_KEY, None)
    je._save_state(conn, jstate)
    render_day.reset_memo()

    # Plain dict for live locations: first head has his settlement as prior
    # location, the rest start unplaced ("").
    locations = {cast_cids[0]: cast_sids[0]}
    expected_priors = {
        cid: (cast_sids[0] if i == 0 else "")
        for i, cid in enumerate(cast_cids)
    }

    # RD1: on that day at 07:30 nothing is placed and no record exists.
    print("\nRD1. account day at 07:30 before hall hours")
    res1 = render_day.on_tick(conn, acct_day * 1440 + 7 * 60 + 30, locations)
    rec1 = je._load_state(conn).get(render_day.RENDER_DAY_KEY)
    check(
        "RD1: at 07:30 nothing is placed in the hall and no record exists",
        res1 == {"in": [], "home": []}
        and rec1 is None
        and locations == {cast_cids[0]: cast_sids[0]}
        and render_day.away_cids(conn) == set(),
        f"res1={res1} rec1={rec1} locations={locations}",
    )

    # RD2: at 08:00 on_tick returns every cast soul under "in", each is in the
    # hall (send_to places directly when off-stage), record holds prior
    # locations, away_cids returns them.
    print("\nRD2. account day at 08:00 places cast in hall and records prior locations")
    res2 = render_day.on_tick(conn, acct_day * 1440 + 8 * 60, locations)
    rec2 = je._load_state(conn).get(render_day.RENDER_DAY_KEY) or {}
    away2 = render_day.away_cids(conn)
    check(
        "RD2: at 08:00 on_tick returns all cast under 'in', places each in hall, saves prior locations, and away_cids matches",
        set(res2.get("in") or []) == set(cast_cids)
        and res2.get("home") == []
        and all(locations.get(c) == hall for c in cast_cids)
        and rec2.get("day") == acct_day
        and rec2.get("placed") == expected_priors
        and away2 == set(cast_cids),
        f"res2={res2} loc={locations} rec2={rec2} away2={away2}",
    )

    # RD3: at 12:00 a second on_tick moves nobody already in the hall and does
    # not rewrite the prior locations in the record.
    print("\nRD3. account day at 12:00 idempotence")
    res3 = render_day.on_tick(conn, acct_day * 1440 + 12 * 60, locations)
    rec3 = je._load_state(conn).get(render_day.RENDER_DAY_KEY) or {}
    check(
        "RD3: at 12:00 second on_tick moves nobody already in the hall and preserves prior locations in record",
        res3 == {"in": [], "home": []}
        and all(locations.get(c) == hall for c in cast_cids)
        and rec3.get("placed") == expected_priors,
        f"res3={res3} loc={locations} rec3={rec3}",
    )

    # RD4: a "load" at 12:30: delete the cast's keys from locations and reset
    # the module memo; the next on_tick puts them back in the hall (the
    # record's prior locations unchanged).
    print("\nRD4. simulated load at 12:30 re-asserts hall placement without overwriting priors")
    for c in cast_cids:
        locations.pop(c, None)
    render_day.reset_memo()
    res4 = render_day.on_tick(conn, acct_day * 1440 + 12 * 60 + 30, locations)
    rec4 = je._load_state(conn).get(render_day.RENDER_DAY_KEY) or {}
    check(
        "RD4: after deleting cast from locations and resetting memo at 12:30, next on_tick puts them back in hall with prior locations unchanged",
        set(res4.get("in") or []) == set(cast_cids)
        and all(locations.get(c) == hall for c in cast_cids)
        and rec4.get("placed") == expected_priors,
        f"res4={res4} loc={locations} rec4={rec4}",
    )

    # RD5: at 17:00 everyone goes home: none is listed in a room of the keep,
    # the record is cleared, away_cids is empty.
    print("\nRD5. account day at 17:00 sends cast home and clears record")
    res5 = render_day.on_tick(conn, acct_day * 1440 + 17 * 60, locations)
    rec5 = je._load_state(conn).get(render_day.RENDER_DAY_KEY)
    away5 = render_day.away_cids(conn)
    in_keep5 = [
        c for c in cast_cids if render_day._in_keep(conn, locations.get(c), fort_id)
    ]
    check(
        "RD5: at 17:00 everyone goes home, none is listed in the keep, record is cleared, away_cids is empty",
        set(res5.get("home") or []) == set(cast_cids)
        and res5.get("in") == []
        and not in_keep5
        and rec5 is None
        and away5 == set(),
        f"res5={res5} in_keep5={in_keep5} loc={locations} rec5={rec5} away5={away5}",
    )

    # RD6: a stale record (day = yesterday) on an ordinary day is cleared by
    # the first on_tick and its souls are no longer listed in the keep.
    print("\nRD6. stale record from yesterday cleared on ordinary day")
    ord_day = acct_day + 1
    jstate = je._load_state(conn)
    jstate[render_day.RENDER_DAY_KEY] = {
        "day": ord_day - 1,
        "placed": {c: "" for c in cast_cids},
    }
    je._save_state(conn, jstate)
    for c in cast_cids:
        locations[c] = hall
    render_day.reset_memo()
    res6 = render_day.on_tick(conn, ord_day * 1440 + 9 * 60, locations)
    rec6 = je._load_state(conn).get(render_day.RENDER_DAY_KEY)
    in_keep6 = [
        c for c in cast_cids if render_day._in_keep(conn, locations.get(c), fort_id)
    ]
    check(
        "RD6: stale record from yesterday is cleared by first on_tick and souls are no longer in the keep",
        set(res6.get("home") or []) == set(cast_cids)
        and rec6 is None
        and not in_keep6
        and render_day.away_cids(conn) == set(),
        f"res6={res6} rec6={rec6} in_keep6={in_keep6} loc={locations}",
    )

    # RD7: an ordinary day with no record: on_tick returns empty lists and
    # (count the calls by patching) reads the finance state at most once
    # across ten ticks of the same day.
    print("\nRD7. ordinary day with no record reads finance state at most once across 10 ticks")
    ord_day2 = acct_day + 2
    render_day.reset_memo()
    orig_load = fe._load_state
    load_calls = [0]

    def _counted_load(c):
        load_calls[0] += 1
        return orig_load(c)

    fe._load_state = _counted_load
    try:
        outs7 = [
            render_day.on_tick(conn, ord_day2 * 1440 + (8 * 60 + i * 30), locations)
            for i in range(10)
        ]
    finally:
        fe._load_state = orig_load
    check(
        "RD7: ordinary day returns empty lists and reads finance state at most once across 10 ticks",
        all(o == {"in": [], "home": []} for o in outs7) and load_calls[0] <= 1,
        f"load_calls={load_calls[0]} outs7={outs7[:2]}",
    )

    # RD8: a cast soul who is dead is not placed.
    print("\nRD8. dead cast soul is not placed")
    dead_cid = cast_cids[0]
    alive_cids = cast_cids[1:]
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_cid}
    )
    try:
        locations.clear()
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()
        cast8 = render_day.cast(conn, acct_day)
        res8 = render_day.on_tick(conn, acct_day * 1440 + 8 * 60, locations)
        check(
            "RD8: dead cast soul is omitted from cast() and not placed by on_tick",
            dead_cid not in cast8
            and dead_cid not in (res8.get("in") or [])
            and dead_cid not in locations
            and set(res8.get("in") or []) == set(alive_cids)
            and all(locations.get(c) == hall for c in alive_cids),
            f"cast8={cast8} res8={res8} loc={locations}",
        )
    finally:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = false", {"id": dead_cid}
        )
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()

    # RD11-RD13 (orchestrator, 2026-11-10, after review A): WHAT THE HALL DOES NOT OWN.
    print("\nRD11-13. a head the lord moved, gaoled, or is talking to")
    other_room = _rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.id <> $h RETURN r.id ORDER BY r.id", {"f": fort_id, "h": hall})
    other_room = other_room[0][0] if other_room else None
    real_conf, real_talk = render_day._confined, render_day._in_lords_talk
    try:
        locations.clear()
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()
        render_day.on_tick(conn, acct_day * 1440 + 8 * 60, locations)
        a_cid, b_cid = cast_cids[0], cast_cids[1]
        if other_room:
            locations[a_cid] = other_room                      # the lord led him to another room
            r11 = render_day.on_tick(conn, acct_day * 1440 + 10 * 60, locations)
            check("RD11: a head the lord moved to another room of the keep is not walked back to the hall",
                  locations.get(a_cid) == other_room and a_cid not in (r11.get("in") or []),
                  f"loc={locations.get(a_cid)} res={r11}")
        else:
            check("RD11: the keep has a second room to lead a head to", False, "no room found")
        # 17:00: a_cid is in a cell, b_cid is in the lord's talk; the rest go home.
        render_day._confined = lambda c, cid: cid == a_cid
        render_day._in_lords_talk = lambda cid: cid == b_cid
        a_loc, b_loc = locations.get(a_cid), locations.get(b_cid)
        render_day.on_tick(conn, acct_day * 1440 + 17 * 60, locations)
        rec12 = (je._load_state(conn).get(render_day.RENDER_DAY_KEY) or {}).get("placed") or {}
        check("RD12: a gaoled head is left exactly where he is, and render day lets go of him",
              locations.get(a_cid) == a_loc and a_cid not in rec12,
              f"loc={locations.get(a_cid)} was={a_loc} rec={sorted(rec12)}")
        check("RD13: a head in the lord's talk is not sent home at 17:00 and stays on the record",
              locations.get(b_cid) == b_loc and list(rec12) == [b_cid]
              and render_day.away_cids(conn) == {b_cid},
              f"loc={locations.get(b_cid)} was={b_loc} rec={sorted(rec12)}")
        render_day._in_lords_talk = lambda cid: False
        render_day.on_tick(conn, acct_day * 1440 + 17 * 60 + 5, locations)
        rec13 = je._load_state(conn).get(render_day.RENDER_DAY_KEY)
        check("RD13b: when the talk ends he goes home on the next tick and the record closes",
              locations.get(b_cid) != hall and not rec13,
              f"loc={locations.get(b_cid)} rec={rec13}")
    finally:
        render_day._confined, render_day._in_lords_talk = real_conf, real_talk
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()

    # RD10 (orchestrator, 2026-11-10): THE MONTH STRUCK AFTER THE DAY'S FIRST TICK. A stride that
    # crosses midnight runs the schedule pass before the day passes (world_clock.advance), so on
    # the 1st the first tick can come before finance_engine._run_month has written the ride. The
    # cast must not be remembered as empty for the whole day.
    print("\nRD10. the ride written after the day's first tick")
    saved_rides = fe._load_state(conn).get("render_rides")
    try:
        fs10 = fe._load_state(conn)
        fs10.pop("render_rides", None)
        fe._save_state(conn, fs10)
        locations.clear()
        render_day.reset_memo()
        res10a = render_day.on_tick(conn, acct_day * 1440 + 10, locations)      # 00:10, nothing yet
        fs10 = fe._load_state(conn)
        fs10["render_rides"] = saved_rides
        fe._save_state(conn, fs10)                                               # the month is struck
        res10b = render_day.on_tick(conn, acct_day * 1440 + 8 * 60 + 5, locations)
        live10 = [c for c in cast_cids]
        check(
            "RD10: a ride written after the 1st's first tick still brings the heads to the hall at 08:05",
            res10a == {"in": [], "home": []}
            and set(res10b.get("in") or []) == set(live10)
            and all(locations.get(c) == hall for c in live10),
            f"res10a={res10a} res10b={res10b} loc={locations}",
        )
        # and an ordinary day's empty cast is NOT re-read every hour (the re-read is the 1st's only)
        calls = {"n": 0}
        orig_load = fe._load_state

        def _counting(c):
            calls["n"] += 1
            return orig_load(c)

        fe._load_state = _counting
        try:
            render_day.reset_memo()
            jst = je._load_state(conn)
            jst.pop(render_day.RENDER_DAY_KEY, None)
            je._save_state(conn, jst)
            ordinary = acct_day + 9
            for h in (6, 9, 12, 15):
                render_day.on_tick(conn, ordinary * 1440 + h * 60, {})
        finally:
            fe._load_state = orig_load
        check("RD10b: on an ordinary day the finance state is read once, not once an hour",
              calls["n"] <= 1, f"reads={calls['n']}")
    finally:
        fs10 = fe._load_state(conn)
        fs10["render_rides"] = saved_rides
        fe._save_state(conn, fs10)
        jstate = je._load_state(conn)
        jstate.pop(render_day.RENDER_DAY_KEY, None)
        je._save_state(conn, jstate)
        render_day.reset_memo()

    # RD9: no LOCATED_IN edge of any cast soul changed across the whole run.
    print("\nRD9. durable LOCATED_IN edges of cast souls unchanged")
    after_edges = _located_in_map(conn, cast_cids)
    check(
        "RD9: no LOCATED_IN edge of any cast soul changed across the whole run",
        after_edges == before_edges,
        f"before={before_edges} after={after_edges}",
    )


def main():
    print("=== render_day probe ===")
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
