"""Headless HTTP scenario - the lord's moot HEARING (Crimes & Punishment C5a).

Boots real uvicorn on a copy of a world, stages a Friday docket of five cases
(3 to be heard, 2 to be read out), stands the player - the judge - in the
great hall at nine, and drives the hearing over HTTP, no browser:

    GET  /api/room            the room payload's `moot` field is due
    POST /api/moot/convene    the cast is seated, the lesser matters are read
                              out in ONE fixed narration, the first heard case
                              is called
    POST /api/moot/proceed    the queue (chair, accuser, accused, witnesses)
    POST /api/moot/doom       the judge's chips: send_to_shire, acquit,
                              hear_next (and a refused doom)
    POST /api/moot/adjourn    the Chancellor dooms what is left, the hall is
                              released

and asserts, on the world re-opened after the server has quit: the deed
outcomes, the cases settled (or bound over, or put off), the sitting resolved,
the hall released, and that NO court turn carried canned text.

LLM DOWN (the default; SOVEREIGN_NO_LLM=1): every court beat is NARRATION -
no turn speaks. That is the structural run, and it must pass. With `--llm`
the real model is awaited and at least one court turn must speak a line of
its own (never the fallback). A scenario cannot judge prose; the user still
hand-tests the feel.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\moot_hearing_scenario.py [--llm] [backend_dir] [world_copy_dir] [port]

The source world is SOVEREIGN_PROBE_SRC_DB, else the newest booted world in
backend/db/.probe_cache (the probe runner's), else the backend's own
worlds/legacy. Scratch goes to SOVEREIGN_PROBE_WORK_DIR when the runner sets
it, else a temp dir that is removed on a green run.
"""
import datetime
import glob
import os
import shutil
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import follow_probe as fp  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []

FALLBACK_LINES = ("I cannot find my words.",)


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _src_world(backend_dir: str) -> str:
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env and os.path.exists(env):
        return env
    main = sh.find_main_checkout(backend_dir)
    cached = sorted(
        glob.glob(os.path.join(main, "backend", "db", ".probe_cache", "*",
                               "world.kuzu")),
        key=os.path.getmtime, reverse=True)
    if cached:
        return cached[0]
    legacy = ph.resolve_src_db(backend_dir)
    if os.path.exists(legacy):
        return legacy
    alt = os.path.join(main, "backend", "worlds", "legacy", "world.kuzu")
    if os.path.exists(alt):
        return alt
    raise SystemExit("no source world found (set SOVEREIGN_PROBE_SRC_DB)")


def _post(server, path, payload=None, expect_error=False, timeout=120.0):
    """POST; an HTTP error is returned as {'_error': text} when expected."""
    try:
        return server.post(path, payload if payload is not None else {},
                           timeout=timeout)
    except RuntimeError as exc:
        if expect_error:
            return {"_error": str(exc)}
        raise


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--llm"]
    with_llm = "--llm" in sys.argv[1:]
    backend_dir = (os.path.abspath(args[0])
                   if args and os.path.isdir(args[0]) else _BACKEND)
    src_db = _src_world(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)

    made_tmp = False
    if len(args) > 1 and args[1]:
        work_dir = os.path.abspath(args[1])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"],
                                "moot_hearing_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="moot_hearing_")
        made_tmp = True
    port: Optional[int] = None
    if len(args) > 2:
        try:
            port = int(args[2])
        except ValueError:
            port = None
    sh.copy_world(src_db, work_dir)

    # ------------------------------------------------------------------
    # Phase 0 - stage the docket straight into the world copy (pre-boot)
    # ------------------------------------------------------------------
    from db import deeds
    from db import justice_engine as je
    from db import justice_model as jm
    from db import moot_probe as mp
    from db import moot_session as ms

    db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        ph.wire(conn)
        pid, county, fort = mp._player_seat(conn)
        assert pid and county and fort, "the player holds no county seat here"
        today = mp._today_ord(conn)
        base = jm.next_moot_day(today)
        chair = ms.chair_of(conn, fort) or {}
        chair_id = chair.get("cid") or ""
        print(f"[scenario] player {pid[:8]}, county {county}, fort {fort}, "
              f"moot day ordinal {base} (today {today}), chair "
              f"{chair.get('name')}", flush=True)

        residents = [r[0] for r in fp.rows(conn, """
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure'
              AND coalesce(c.is_dead, false) = false
              AND coalesce(c.is_placeholder, false) = false
              AND NOT 'Player' IN c.roles
            RETURN DISTINCT c.id ORDER BY c.id""", {"fid": fort})]
        pool = [c for c in residents if c != chair_id]
        assert len(pool) >= 9, f"too few enriched residents ({len(pool)})"
        (PLAINTIFF, VICTIM, W1, W2, X1, X2, X3, X4, X5) = pool[:9]

        mp._clear_docket(conn, county)
        t0 = (base - 3) * 1440
        cases = {
            "murder": mp._case(conn, "mh_murder", "murder", X1, county, fort,
                               t0 + 5, victim=VICTIM, accuser=PLAINTIFF),
            "poison": mp._case(conn, "mh_poison", "poison", X2, county, fort,
                               t0 + 6, accuser=PLAINTIFF),
            "embezzle": mp._case(conn, "mh_emb", "embezzlement", X3, county,
                                 fort, t0 + 7, accuser=PLAINTIFF),
            "theft1": mp._case(conn, "mh_theft1", "theft", X4, county, fort,
                               t0 + 8, victim=VICTIM),
            "theft2": mp._case(conn, "mh_theft2", "theft", X5, county, fort,
                               t0 + 9, victim=VICTIM),
        }
        murder_deed = je._deed_id_of(conn, je.case_of(conn, cases["murder"]))
        for w in (W1, W2):
            deeds.learn(conn, w, murder_deed, "saw", t0)
        # the moot day at nine
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = 540",
                     {"d": datetime.date.fromordinal(base)})
        ev = ms.seed_day(conn, fort, base)
        sitting = ms.sitting_of(conn, ev)
        assert sitting and sitting["room_id"], "the sitting has no hall"
        HALL = sitting["room_id"]
        heard0 = list(sitting["detail"]["heard"])
        read0 = list(sitting["detail"]["read"])
        CAST = [m["cid"] for m in ms.cast_of(conn, sitting)]
        print(f"[scenario] sitting {ev} in {sitting['room_name']} ({HALL}); "
              f"heard {heard0}; read {read0}", flush=True)
    finally:
        fp.close_world(db, conn)

    heard_ok = (heard0 == [cases["murder"], cases["poison"],
                           cases["embezzle"]]
                and sorted(read0) == sorted([cases["theft1"],
                                             cases["theft2"]]))
    check("staged: the docket is 3 heard (by severity) + 2 read", heard_ok,
          f"heard={heard0} read={read0}")

    roles_seen: List[str] = []
    spoken: List[str] = []
    narrations_all: List[str] = []

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True,
                           no_llm=not with_llm) as server:
        server.wait_healthy(timeout_s=180.0)
        check("the realm answers on a world copy", True)
        if with_llm:
            server.wait_llama(timeout_s=300.0)
            check("the dialogue model is ready", True)

        # ---- not a moot yet: the state is dead, the council state is not it
        st = server.get("/api/moot/state")
        check("no hearing live: /api/moot/state is {live: false}",
              st.get("live") is False, str(st))

        # ---- the judge stands in the great hall; the room says a moot is due
        server.get(f"/api/dev/teleport/{HALL}")
        # The cast WALKS to the hall in play (the summons); a scenario cannot
        # wait on feet inside the player's own building (send_to walks, never
        # places, there), so the walk is stood in for by the dev placement.
        for _cid in CAST:
            server.get(f"/api/dev/place/{_cid}/{HALL}")
        room = server.room() or {}
        moot = room.get("moot") or {}
        check("/api/room carries a `moot` field for the player's own moot",
              bool(moot) and moot.get("ev_id") == ev, str(moot))
        check("...the player is its judge, and it is here",
              moot.get("is_judge") is True and moot.get("here") is True,
              str(moot))
        check("...3 to be heard, 2 to be read out",
              moot.get("heard") == 3 and moot.get("read") == 2, str(moot))
        check("the council field is absent (a moot is not a council)",
              not room.get("council"), str(room.get("council")))

        # ---- convene refused to the wrong caller? (state checks first)
        bad = _post(server, "/api/moot/doom", {"verb": "doom_bot"},
                    expect_error=True)
        check("a doom with no hearing live is refused (409)",
              "409" in str(bad.get("_error", "")), str(bad))

        # ---- THE CONVENE
        cv = _post(server, "/api/moot/convene", {})
        check("the moot convenes", cv.get("convened") is True, str(cv)[:400])
        check("the lesser matters are read out in ONE narration line",
              bool(cv.get("narration"))
              and len(cv.get("read_out") or []) == 2
              and cv["narration"].count("*") >= 2, str(cv)[:400])
        check("...it is narration, not speech (starts and ends with *)",
              cv.get("narration", "").startswith("*")
              and cv["narration"].endswith("*"), cv.get("narration", ""))
        court = cv.get("court") or {}
        check("the court payload: judge, a called case with a header",
              court.get("live") is True and court.get("court_role") == "judge"
              and bool((court.get("case") or {}).get("crime_word")),
              str(court))
        check("...the first called case is the murder (most severe)",
              (court.get("case") or {}).get("crime") == "murder",
              str(court.get("case")))
        check("...2 heard cases remain after it", court.get("remaining") == 2,
              str(court))
        chip_verbs = [c["verb"] for c in court.get("chips") or []]
        check("...the judge's chips: the case's dooms + hear it next week + "
              "Adjourn",
              "doom_wergild" in chip_verbs and "doom_hang" in chip_verbs
              and "acquit" in chip_verbs and "send_to_shire" in chip_verbs
              and "hear_next" in chip_verbs and "adjourn" in chip_verbs
              and "doom_bot" not in chip_verbs, str(chip_verbs))

        # the council's own door is shut while the moot sits
        cst = server.get("/api/council/state")
        check("/api/council/state does not mistake the moot for a council",
              cst.get("live") is False, str(cst))
        again = _post(server, "/api/moot/convene", {}, expect_error=True)
        check("a second convene is refused while a sitting is live",
              "409" in str(again.get("_error", "")), str(again)[:200])
        # the room refresh runs council_rise_check + moot_rise_check: the
        # judge is at the bar, so neither may close the court
        server.room()
        check("the room refresh does not close the live court",
              server.get("/api/moot/state").get("live") is True)

        # ---- THE QUEUE: chair, accuser, accused, witnesses
        order: List[str] = []
        for _ in range(14):
            pr = _post(server, "/api/moot/proceed")
            narrations_all.extend(pr.get("narrations") or [])
            if pr.get("role"):
                order.append(pr["role"])
            if pr.get("spoke"):
                line = (pr.get("turn") or {}).get("speech") or ""
                spoken.append(line)
            if pr.get("awaiting_doom"):
                break
        roles_seen = order
        check("the queue ran chair -> accuser -> accused -> witnesses",
              order[:3] == ["chair", "accuser", "accused"]
              and all(r == "witness" for r in order[3:]) and len(order) >= 3,
              str(order))
        check("...then the court awaits the judge's doom",
              (server.get("/api/moot/state") or {}).get("awaiting_doom")
              is True)
        check("no court turn carries canned text",
              all(s.strip() not in FALLBACK_LINES for s in spoken),
              str(spoken))
        if not with_llm:
            check("LLM down: no court turn SPOKE (narration only)",
                  spoken == [], str(spoken))
            check("...the silent beats were narrated as fixed narration",
                  len(narrations_all) >= len(order)
                  and all(n.startswith("*") and n.endswith("*")
                          for n in narrations_all), str(narrations_all))
        else:
            check("LLM up: at least one court turn spoke a line of its own",
                  any(s.strip() for s in spoken), str(spoken))

        # ---- DOOM BY CHIP
        refused = _post(server, "/api/moot/doom", {"verb": "doom_bot"},
                        expect_error=True)
        check("a doom the case's menu does not hold is refused (blood: no bot)",
              "409" in str(refused.get("_error", "")), str(refused)[:200])

        d1 = _post(server, "/api/moot/doom", {"verb": "send_to_shire"})
        check("doom 1 (murder): bound over to the shire",
              d1.get("ok") is True and d1.get("applied") == "bind_over",
              str(d1)[:300])
        check("...the doom is narrated and the next case is called (poison)",
              bool(d1.get("narrations"))
              and (d1.get("next_case") or {}).get("crime") == "poison",
              str(d1.get("next_case")))
        narrations_all.extend(d1.get("narrations") or [])
        if d1.get("spoke"):
            spoken.append((d1.get("turn") or {}).get("speech") or "")

        pr = _post(server, "/api/moot/proceed")   # one beat of the poison case
        narrations_all.extend(pr.get("narrations") or [])
        check("a poison-case beat runs after the doom (chair opens it)",
              pr.get("role") == "chair" or pr.get("awaiting_doom") is not None,
              str(pr)[:200])

        d2 = _post(server, "/api/moot/doom", {"verb": "acquit"})
        check("doom 2 (poison): acquitted", d2.get("ok") is True
              and d2.get("applied") == "acquit", str(d2)[:300])
        check("...the embezzlement is called next",
              (d2.get("next_case") or {}).get("crime") == "embezzlement",
              str(d2.get("next_case")))

        d3 = _post(server, "/api/moot/doom", {"verb": "hear_next"})
        check("doom 3 (embezzlement): put off - hear it next week",
              d3.get("ok") is True and d3.get("applied") == "hear_next",
              str(d3)[:300])
        s3 = d3.get("court") or {}
        check("...the heard list is spent: finished, only Adjourn remains",
              s3.get("finished") is True
              and [c["verb"] for c in s3.get("chips") or []] == ["adjourn"],
              str(s3))
        nodoom = _post(server, "/api/moot/doom", {"verb": "acquit"},
                       expect_error=True)
        check("a doom with no case called is refused",
              "409" in str(nodoom.get("_error", "")), str(nodoom)[:200])
        check("no court beat carries canned text (narration lines are fixed "
              "third-person)",
              all(s.strip() not in FALLBACK_LINES for s in spoken))

        # ---- THE RISE
        aj = _post(server, "/api/moot/adjourn")
        check("the moot adjourns", aj.get("adjourned") is True, str(aj)[:300])
        check("...the hearing is no longer live",
              server.get("/api/moot/state").get("live") is False)
        check("...and the room no longer shows a live court",
              not ((server.room() or {}).get("moot") or {}).get("live"))
        again = _post(server, "/api/moot/adjourn", {}, expect_error=True)
        check("a second adjourn is refused (nothing sits)",
              "409" in str(again.get("_error", "")), str(again)[:200])
        log_text = server.log_text()
        check("the server never raised in the moot lane",
              "[moot] convene failed" not in log_text
              and "[moot] proceed failed" not in log_text
              and "[moot] doom failed" not in log_text
              and "[moot] the rising failed" not in log_text)

    # ------------------------------------------------------------------
    # Phase 2 - the world, re-opened after the server has quit
    # ------------------------------------------------------------------
    db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        from db import order_engine as oe

        def state(key):
            c = je.case_of(conn, cases[key])
            return (c or {}).get("state"), (c or {}).get("court"), c

        st_m, court_m, _ = state("murder")
        check("murder: bound over to the shire (state bound_over, court shire)",
              st_m == "bound_over" and court_m == "shire", f"{st_m}/{court_m}")
        st_p, _c, case_p = state("poison")
        check("poison: settled by the judge's acquittal",
              st_p == "settled"
              and (case_p["detail_obj"].get("doom") or {}).get("kind")
              == "acquitted", str(case_p["detail_obj"].get("doom")))
        did_p = je._deed_id_of(conn, case_p)
        d_row = fp.rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment",
                        {"d": did_p})
        check("...the deed's outcome is written (acquitted)",
              bool(d_row) and d_row[0][0] == "acquitted", str(d_row))
        st_e, _c, case_e = state("embezzle")
        check("embezzlement: put off - still before the court, marked "
              "hear_next, NOT doomed at the rise",
              st_e in je.DOCKET_STATES
              and case_e["detail_obj"].get("hear_next") is True
              and not case_e["detail_obj"].get("doom_applied"),
              f"{st_e} {case_e['detail_obj']}")
        for key in ("theft1", "theft2"):
            st_t, _c, case_t = state(key)
            check(f"{key}: read out and doomed by the Chancellor at the "
                  f"convene",
                  st_t in ("settled", "bound_over")
                  and bool((case_t["detail_obj"].get("doom") or {}).get("kind")
                           or case_t["detail_obj"].get("doom_applied")),
                  f"{st_t} {case_t['detail_obj']}")
        ev_row = fp.rows(conn, "MATCH (e:EventNode {id: $e}) RETURN e.state",
                         {"e": ev})
        check("the sitting is RESOLVED", bool(ev_row)
              and ev_row[0][0] == "resolved", str(ev_row))
        stuck = [cid for cid, rec in (oe._load(conn) or {}).items()
                 if isinstance(rec, dict) and rec.get("room") == HALL
                 and rec.get("kind") in ("goto", "avoid")
                 and not rec.get("by")]
        check("THE HALL IS RELEASED: no goto/avoid order on it survives",
              stuck == [], str(stuck))
    finally:
        fp.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        print(f"[scenario] kept {work_dir} for the autopsy", flush=True)
        sys.exit(1)
    if made_tmp:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
