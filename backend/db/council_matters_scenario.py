"""Headless HTTP scenario - the absent council carries what the lord TABLED and
nothing else (Matters epic P3; plans/matters.md A1.1, A1.10, B7 point 3).

THE LAW UNDER TEST (real uvicorn on a world copy, no browser, no model)
  * the lord tables a work (POST /api/finance/proposal) and a dawn-seeded acute
    matter he did NOT table presses on the sitting (an unpaid debt falling due);
  * the sitting's day comes; the lord is NOT in the hall; the world clock is
    spent with POST /api/tick until the table has sat without him;
  * the TABLED work has started (the table carried it and the council's one door
    applied it - the county's active work, a `council` decision in the log); the
    agenda is empty (popped on settle);
  * the UNTABLED acute matter was never applied (no `repay_loan` decision, the
    debt's matter still stands on the docket, nothing spent on it).

The keyed votes are the table's own die, so the scenario PINS them: it computes,
before boot, a matter id whose per-councillor votes (council_session.
_absent_votes, the function the table itself votes with) carry the work - the
same way council_matters_probe does - and tables it under that id.

Usage (the source world is read-only: it is COPIED first):
    set SOVEREIGN_WORLD_DIR=<a world dir holding world.kuzu>   (e.g. backend\\db\\.probe_cache\\<hash>
                                                                  or backend\\worlds\\<id>)
    backend\\.venv\\Scripts\\python.exe backend\\db\\council_matters_scenario.py [backend_dir] [world_copy_dir] [port]

This is a PATH test for the mechanics: it cannot judge the prose of the account.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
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


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1]) if len(sys.argv) > 1
                   and os.path.isdir(sys.argv[1]) else _BACKEND)
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    own_tmp = False
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "council_matters_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="council_matters_")
        own_tmp = True
    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None
    sh.copy_world(src_db, work_dir)

    # ---------------------------------------------------------------- staging
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        from db import council_session as cs
        from db import finance_engine as fe
        from db import idle_engine as ie
        pid, place = ph.world_ids(conn)
        fort = ie.fort_of_room(conn, place) or place
        hall = cs.council_room(conn, fort)
        title = cs.fiscal_title(conn, None, pid)
        if not (pid and fort and hall and title):
            print("SKIP: the lord holds no title / this keep has no council hall")
            return
        TID = title["id"]
        today = fe._rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day = next(d for d in (today + datetime.timedelta(days=i) for i in range(1, 15))
                   if cs.is_council_day(d) and d.day != 1)
        ev_id = cs.event_id(fort, day)
        seated, _ex = cs.attendees(conn, fort, pid)
        if len(seated) < 2:
            print("SKIP: no table to seat")
            return
        seat_dicts = [{"cid": m["cid"], "name": m.get("name") or ""} for m in seated]
        # PIN THE KEYED VOTES: a matter id the table's own die carries.
        mid = None
        for k in range(600):
            cand = f"sc_work_{k}"
            votes = cs._absent_votes(conn, ev_id, seat_dicts, tail=cand, pid=pid,
                                     title_id=TID)
            if cs._majority(votes) == "for":
                mid = cand
                break
        if not mid:
            print("SKIP: could not pin the keyed votes")
            return
        out_room = next((r[0] for r in ph.rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
                  "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
                  "RETURN r.id ORDER BY r.id", {"f": fort, "h": hall[0]})), None)
        if not out_room:
            print("SKIP: no second room to stand in")
            return
        # money for the work, and a debt falling due that the sitting would be
        # called on (it must NEVER be applied without the lord's tabling)
        st = fe._load_state(conn)
        st["loan_sched"] = {"sc_loan": {"amount": 4800, "day_due": day.toordinal() + 3}}
        st["loans"] = {"sc_loan": {"creditor_name": "the abbey", "amount": 4800,
                                   "day_due": day.toordinal() + 3}}
        st.pop("agenda", None)
        st.pop("proposal", None)
        st["decisions"] = []
        fe._save_state(conn, st)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 500000", {"t": TID})
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 420",
                     {"d": day})
        print(f"[scenario] council day {day} ({ev_id}); table of {len(seat_dicts)}; "
              f"work matter id {mid}; lord stands in {out_room}", flush=True)
    finally:
        ph.close_world(db, conn)

    # ------------------------------------------------------------------- run
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        check("the realm answers on a world copy", True)
        server.room()
        server.get(f"/api/dev/teleport/{out_room}")   # the lord is NOT in the hall

        eco = server.get("/api/finance/economy")
        t = next((x for x in eco.get("titles") or [] if x["id"] == TID), None)
        pick = None
        for c in ((t or {}).get("works") or {}).get("counties") or []:
            for key, spec in sorted((c.get("startable") or {}).items(),
                                    key=lambda kv: kv[1]["cost_d"]):
                if spec.get("ok"):
                    pick = (c["county_id"], key)
                    break
            if pick:
                break
        if not pick:
            print("SKIP: no work can be started on this world")
            return
        county_id, work_key = pick
        check("no work is under way yet", all(
            not c.get("active") for c in ((t or {}).get("works") or {}).get("counties") or []
            if c["county_id"] == county_id))
        r = server.post("/api/finance/proposal", {
            "title_id": TID, "kind": "start_work", "matter_id": mid,
            "args": {"title_id": TID, "county_id": county_id, "key": work_key}})
        check("the lord tables the work (the agenda holds it)", r.get("ok") is True
              and (r.get("proposal") or {}).get("matter_id") == mid, str(r))
        m0 = server.get("/api/matters")
        check("the docket shows the debt as a matter that waits on him (not tabled)",
              any(x["id"].startswith(f"fiscal:{TID}:loan_due") and not x["tabled"]
                  for x in m0.get("matters") or []), str([x["id"] for x in m0.get("matters") or []]))

        # spend the lord's time: the sitting is minted, gathers, and - the lord
        # being elsewhere - sits without him
        for _ in range(20):
            server.tick(15)
        eco = server.get("/api/finance/economy")
        t = next((x for x in eco.get("titles") or [] if x["id"] == TID), None)
        active = next((c.get("active") for c in ((t or {}).get("works") or {}).get("counties") or []
                       if c["county_id"] == county_id), None)
        log = server.log_text()
        check("the table sat without him ('sat without the lord' in the server log)",
              "sat without the lord" in log, "no absent sitting in the log")
        check("the TABLED work has STARTED (the table carried it and applied it)",
              bool(active) and active.get("key") == work_key, str(active))
        decs = eco.get("decisions") or []
        check("...as a council decision in the finance log",
              any(d.get("kind") == "start_work" and d.get("by") == "council" and d.get("ok")
                  for d in decs), str(decs[-4:]))
        m1 = server.get("/api/matters")
        check("the agenda is empty (popped on settle)", not m1.get("agenda"), str(m1.get("agenda")))
        check("the UNTABLED acute matter was never applied (no repay_loan decision)",
              not any(d.get("kind") == "repay_loan" for d in decs), str(decs))
        check("...and it still waits on the docket",
              any(x["id"].startswith(f"fiscal:{TID}:loan_due") for x in m1.get("matters") or []),
              str([x["id"] for x in m1.get("matters") or []]))
        bad = [ln for ln in log.splitlines()
               if ("[council]" in ln or "[matters]" in ln) and "skipped:" in ln]
        check("no council / matters guard fired (grep for 'skipped:')", not bad, "\n".join(bad[:8]))
        server.shutdown()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAIL:", f)
    if own_tmp:
        shutil.rmtree(work_dir, ignore_errors=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
