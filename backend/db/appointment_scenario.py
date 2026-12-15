"""Headless HTTP appointment scenario (calendar epic P3).

The lord, waiting in his Great Hall at ten in the morning, asks his page and a
warm acquaintance to a meeting there at noon. The scenario drives the REAL
server over HTTP (no browser): create -> the asks ride the idle pulse -> the
clock turns -> the call at 11:30 sends both on their feet -> at noon the
/api/room refresh OPENS the meeting with a parley of three (the lord + two).

What it proves: the pulse/tick mechanics. It cannot judge feel or prose.

Usage (the booted master world is the cheapest source):
    SOVEREIGN_PROBE_SRC_DB=<booted world.kuzu> \
    backend\\.venv\\Scripts\\python.exe backend\\db\\appointment_scenario.py [backend_dir] [work_dir] [port]
"""
import datetime
import json
import os
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _room_of(server, name_fragment, cid):
    for row in (server.who(name_fragment) or {}).get("souls", []):
        if row.get("cid") == cid:
            return row.get("room")
    return None


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1])
                   if len(sys.argv) > 1 and os.path.isdir(sys.argv[1])
                   else _BACKEND)
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"],
                                "appointment_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="appointment_scenario_")
    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None
    sh.copy_world(src_db, work_dir)

    # ---- phase 0: read the fixtures, then release Kuzu ----------------------
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                            "RETURN c.id")[0][0]
        from db import post_engine
        fort = post_engine.place_of_char(conn, pid)
        keep = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                             "(s:LocationNode) WHERE s.type = 'Structure' "
                             "RETURN s.id, s.name ORDER BY s.id", {"f": fort})
        keep_id = next((k[0] for k in keep if "Keep" in (k[1] or "")),
                       keep[0][0])
        rooms = {}
        for rid, rname, rblob in ph.rows(
                conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                      "(r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.id, r.name, r.blob ORDER BY r.id",
                {"s": keep_id}):
            role = (json.loads(rblob or "{}") or {}).get("room_role") or ""
            rooms.setdefault(role, []).append((rid, rname))
        R_HALL = rooms["great_hall"][0][0]
        R_A = rooms["chapel"][0][0]
        R_B = (rooms.get("kitchen") or rooms.get("buttery"))[0][0]
        page = ph.rows(conn, "MATCH (p:Character) WHERE p.serves_cid = $c "
                             "AND coalesce(p.is_dead, false) = false "
                             "RETURN p.id, p.name ORDER BY p.id",
                       {"c": pid})
        assert page, "the lord keeps no page in this world"
        PAGE, PAGE_NAME = page[0]
        resident = {r[0] for r in ph.rows(conn, """
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure'
            RETURN c.id""", {"fid": fort})}
        cand = [r for r in ph.rows(conn, """
            MATCH (a:Character) WHERE coalesce(a.is_placeholder, false) = false
              AND coalesce(a.is_dead, false) = false AND a.id <> $page
              AND NOT 'Player' IN a.roles
              AND coalesce(a.serves_cid, '') = ''
            RETURN a.id, a.name ORDER BY a.id""", {"page": PAGE})
            if r[0] in resident]
        assert cand, "no named resident of the keep to invite"
        N1, N1_NAME = cand[0]
        print(f"[scenario] lord {pid[:8]} hall={R_HALL[:14]} page={PAGE_NAME}"
              f" guest={N1_NAME}", flush=True)
    finally:
        ph.close_world(db, conn)

    tuesday = datetime.date(1066, 1, 2)         # no council, no moot
    statements = [
        ("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600, "
         "g.orders_state = ''", {"d": tuesday}),
    ]
    for cid, room in ((pid, R_HALL), (PAGE, R_A), (N1, R_B)):
        statements.append(("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                           "(:LocationNode) DELETE r", {"c": cid}))
        statements.append(("MATCH (c:Character {id: $c}), "
                           "(l:LocationNode {id: $l}) "
                           "CREATE (c)-[:LOCATED_IN]->(l)",
                           {"c": cid, "l": room}))
    statements.append(("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                       "WHERE NOT (a)-[:HAS_MET]-(b) "
                       "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": N1}))
    for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        statements.append((f"MATCH (a:Character {{id: $a}})-[r:{t}]->"
                           f"(b:Character {{id: $b}}) SET r.score = 100",
                           {"a": N1, "b": pid}))
    sh.stage_cypher(work_dir, statements)

    # ---- phase 1: the server --------------------------------------------------
    with sh.ScenarioServer(backend_dir, work_dir, port=port) as srv:
        srv.wait_llama()
        # the lord is at the hall; make the server's live map agree
        room0 = srv.room()
        check("start: the lord waits in the Great Hall",
              (room0.get("player_room") or "") == R_HALL,
              str(room0.get("player_room")))
        inv = srv.get("/api/appointment/invitees").get("invitees", [])
        ids = {i["id"] for i in inv}
        check("invitees: the page and the guest are within reach",
              {PAGE, N1} <= ids, str(sorted(ids)[:5]))
        ven = srv.get("/api/appointment/venues").get("venues", [])
        check("venues: the hall is on offer",
              any(v["id"] == R_HALL for v in ven))
        appt = srv.post("/api/appointment/create", {
            "invitees": [PAGE, N1], "venue_id": R_HALL,
            "date": tuesday.isoformat(), "minute": 12 * 60,
            "duration_min": 60, "purpose": "A word on the harvest.",
            "door": "page"})
        aid = appt["id"]
        check("create: the meeting stands, scheduled",
              appt["state"] == "scheduled", json.dumps(appt)[:200])
        check("create: the servant answered yes at once, the guest is 'sent'",
              any(i["cid"] == PAGE and i["answer"] == "yes"
                  for i in appt["invitees"])
              and any(i["cid"] == N1 and i["answer"] == "sent"
                      for i in appt["invitees"]))

        def state():
            for a in srv.get("/api/appointment/list").get("appointments", []):
                if a["id"] == aid:
                    return a
            return {}

        # ---- the asks ride the pulse; the clock turns to 11:20 --------------
        for _ in range(11):                     # 10:00 -> 11:50 in tens
            srv.tick(10)
            srv.pulse(1, gap_s=0)
            time.sleep(1.7)
            t = state()
            if t and t.get("state") != "scheduled":
                break
        a = state()
        print(f"[scenario] state after the ticks: {a.get('state')}",
              flush=True)
        check("call: the meeting is gathering by 11:30-12:00",
              a.get("state") in ("gathering", "open"), str(a.get("state")))
        # one more tick span past noon, refreshing the room as the client does
        opened = None
        for _ in range(8):
            srv.tick(5)
            srv.pulse(1, gap_s=0)
            time.sleep(1.7)
            r = srv.room()
            if (r.get("entry_event") or {}).get("appointment"):
                opened = r
                break
            if (r.get("appointment") or {}).get("state") == "open":
                opened = r
                break
        in_hall = (_room_of(srv, PAGE_NAME.split()[0], PAGE) == R_HALL,
                   _room_of(srv, N1_NAME.split()[0], N1) == R_HALL)
        check("arrive: the page walked to the hall", in_hall[0])
        check("arrive: the guest walked to the hall", in_hall[1])
        check("open: the refresh opened the meeting", opened is not None)
        if opened:
            ev = opened.get("entry_event") or {}
            parts = {p["id"] for p in ev.get("participants", [])}
            check("open: a parley seeded with the lord and both attendees "
                  "(three members)", parts == {PAGE, N1},
                  json.dumps(ev)[:300])
            check("open: no opening line was staged",
                  not ev.get("speech") and not ev.get("action"))
            check("open: the room payload reports the meeting open",
                  (opened.get("appointment") or {}).get("state") == "open")
            check("open: the appointment is listed open",
                  state().get("state") == "open", str(state().get("state")))
        log = srv.log_text()
        check("log: no appointment traceback",
              "[appointment]" not in log or "not advanced" not in log)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("FAILED: " + f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
