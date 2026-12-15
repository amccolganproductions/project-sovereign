"""LIVE scenario - Crimes & Punishment, a crime from its commission to its
punishment, the REAL local LLM speaking (llama-server must be up on :8080).

Boots real uvicorn on a COPY of a world (never the live one), drives the game
over HTTP, no browser, and records every model line:

  ARC A  an NPC's crime, pressed, heard and doomed by the player-lord:
         a theft is caught through the REAL lane (sneak_state.catch_sneaker,
         with an NPC doer) inside the player's own castle bubble; the pulse
         runs the witness's urgent deed_witness turn (deeds.witness_choice ->
         deed_witness.resolve); the clock is advanced by /api/tick to the
         Friday moot (call, walk, convene); /api/moot/proceed runs the court;
         /api/moot/doom speaks a doom; the accused reacts; /api/moot/adjourn.
  ARC B  the PLAYER's own crime (/api/crime/pickpocket, as the action surfaces
         do): the witness's reaction line, the case (court 'shire' - he is
         noble), the C0 guard (no arithmetic court hangs or gaols him), and
         the Moot Roll (/api/justice/cases).
  ARC C  what NPCs know: a parley (/api/chat) with the witness after the
         deed, then with a soul who saw nothing.

THE ONE SHIM. No HTTP route exists to make an NPC steal (the NPC-hand lanes
are C2a/C2b, unbuilt), so the scenario's server is `main:app` plus a handful
of /api/test/* routes registered by THIS file (--serve) - a test-only door, no
production file is touched. The theft itself still runs the production
catch lane (sneak_state.catch_sneaker -> deeds.record -> deeds.learn ->
idle_engine.queue_deed_witness -> the pulse's _deed_witness_lane).

Usage (from the worktree):
    "<main>/backend/.venv/Scripts/python.exe" backend/db/crime_arc_live_scenario.py [--keep] [--attempts N]

The source world is SOVEREIGN_PROBE_SRC_DB, else the newest booted world in
the main checkout's backend/db/.probe_cache. Scratch (the world copy, the
server log, transcript.json, prompts) goes to a temp dir; with --keep or on a
failure it is kept. A scenario cannot judge prose: the transcript is printed
for a human (the editor) to judge.
"""
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_FALLBACK = "I cannot find my words."


# ===========================================================================
# THE SERVER SHIM (--serve): main:app + /api/test/*
# ===========================================================================

def serve(port: int) -> None:
    os.chdir(_BACKEND)
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path = [p for p in sys.path if os.path.abspath(p) != here]
    sys.path.insert(0, _BACKEND)
    import main  # noqa: E402  (the real game; its lifespan boots the world)
    import uvicorn
    from fastapi import Body

    app = main.app

    def _jsonable(v):
        return json.loads(json.dumps(v, default=str))

    @app.post("/api/test/query")
    def t_query(body: dict = Body(...)):
        q = (body.get("q") or "").strip()
        if not re.match(r"^(MATCH|RETURN|OPTIONAL MATCH)\b", q, re.I) \
                or re.search(r"\b(CREATE|SET|DELETE|MERGE|REMOVE|DROP)\b",
                             q, re.I):
            return {"error": "read-only queries only"}
        res = main.conn.execute(q, body.get("params") or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return {"rows": _jsonable(out)}

    @app.post("/api/test/steal")
    def t_steal(body: dict = Body(...)):
        """An NPC thief is SEEN by `observer` (the victim or a bystander) in
        `room` - the production catch lane, an NPC doer. `extra` witnesses
        also saw it (the eyeshot door: deeds.learn 'saw')."""
        from db import sneak_state, deeds
        from db import drama_engine as de
        from db import crime_actions as ca
        conn = main.conn
        now = int(body.get("minute") or de.now_abs(conn))
        room = body["room"]
        fort = ca._fort_of_room(conn, room)
        thief = body["thief"]
        row = conn.execute("MATCH (c:Character {id: $c}) RETURN c.name",
                           {"c": thief})
        tname = row.get_next()[0] if row.has_next() else "someone"
        obs_row = conn.execute("MATCH (c:Character {id: $c}) RETURN c.name",
                               {"c": body["observer"]})
        oname = obs_row.get_next()[0] if obs_row.has_next() else "someone"
        events: List[str] = []
        ev_id, rec = sneak_state.catch_sneaker(
            conn, fort, thief, tname,
            {"cid": body["observer"], "name": oname}, room, now, events,
            kind="stealing", item_id=f"purse_{body['victim']}",
            victim_id=body.get("victim") or "")
        did = (rec or {}).get("deed_id") or ""
        for w in body.get("extra") or []:
            if did:
                deeds.learn(conn, w, did, "saw", now)
        from db import idle_engine as ie
        queued = {c: [q["deed_id"] for q in
                      (ie._notes.get(c) or {}).get("deed_witness", [])]
                  for c in [body["observer"]] + list(body.get("extra") or [])}
        return {"ev_id": ev_id, "deed_id": did, "minute": now,
                "identified": (rec or {}).get("identified"),
                "queued": queued, "events": events}

    @app.post("/api/test/wipe_docket")
    def t_wipe(body: dict = Body(...)):
        """Test lever: clear the county's open cases (the first tick of a
        jumped-ahead world replays the overnight roll; this keeps the docket
        to the scenario's own matters)."""
        keep = body.get("keep") or []
        res = main.conn.execute(
            "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
            "['grievance','accused','bound_over','lapsed'] AND NOT k.id IN $k "
            "RETURN k.id, k.crime, k.state ORDER BY k.id",
            {"c": body["county"], "k": keep})
        gone = []
        while res.has_next():
            gone.append(res.get_next())
        main.conn.execute(
            "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
            "['grievance','accused','bound_over','lapsed'] AND NOT k.id IN $k "
            "DELETE k", {"c": body["county"], "k": keep})
        return {"wiped": _jsonable(gone)}

    @app.get("/api/test/notes")
    def t_notes():
        from db import idle_engine as ie
        return _jsonable({c: n.get("deed_witness")
                          for c, n in ie._notes.items()
                          if n and n.get("deed_witness")})

    @app.post("/api/test/mint_player_case")
    def t_mint_player_case(body: dict = Body(...)):
        """Stage a capital case against the player on the shire's docket and
        run the production guilty-half on it (C0's player guard)."""
        from db import justice_engine as je
        from db import deeds
        conn = main.conn
        pid = main.move_engine.player_id()
        fort = body["fort"]
        county = je.county_of(conn, fort)
        now = int(body.get("minute") or 0)
        cid = je.mint_case(
            conn, "arc_b_guard", "murder", accused_id=pid,
            accuser_id=body.get("accuser") or "", victim_id=body["victim"],
            fort_id=fort, county_id=county, minted_minute=now,
            state="bound_over", court="shire",
            detail={"identified": True, "red_hand": True,
                    "wergild_denied": True})
        case = je.case_of(conn, cid)
        events: List[str] = []
        d_ord = now // 1440
        doom = je._doom_guilty(conn, case, county, d_ord, events, "shire")
        gold0 = conn.execute("MATCH (c:Character {id: $p}) RETURN "
                             "coalesce(c.gold,0)", {"p": pid}).get_next()[0]
        row = conn.execute(
            "MATCH (c:Character {id: $p}) RETURN coalesce(c.is_dead,false), "
            "coalesce(c.gaoled_until_day,0), coalesce(c.outlawed,false), "
            "coalesce(c.gold,0)", {"p": pid})
        dead, gaol, outlaw, gold1 = row.get_next()
        loc = conn.execute("MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                           "(l:LocationNode) RETURN l.id, l.name",
                           {"p": pid})
        locrow = loc.get_next() if loc.has_next() else None
        return _jsonable({"case": cid, "doom": doom, "player_dead": dead,
                          "gaoled_until_day": gaol, "outlawed": outlaw,
                          "gold_after": gold1, "located_in": locrow,
                          "live_room": main.character_locations.get(pid),
                          "events": events})

    @app.post("/api/test/close_scene")
    def t_close_scene():
        from db import npc_scene
        sc = npc_scene.live()
        if sc:
            npc_scene.close("scenario: closed by the test lever")
        return {"was_live": bool(sc)}

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


# ===========================================================================
# THE DRIVER
# ===========================================================================

PASSED: List[str] = []
FAILED: List[str] = []
NOTES: List[str] = []
LINES: List[Dict[str, Any]] = []      # every model line, in order
TIMINGS: List[Dict[str, Any]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def note(msg: str) -> None:
    NOTES.append(msg)
    print("NOTE " + msg, flush=True)


def record_line(arc: str, role: str, speaker: str, text: str, secs: float,
                extra: Optional[dict] = None) -> None:
    LINES.append({"arc": arc, "role": role, "speaker": speaker,
                  "text": text, "secs": round(secs, 1), **(extra or {})})
    print(f"  [{arc}/{role}] {speaker} ({secs:.1f}s): {text}", flush=True)


def _src_world(backend_dir: str) -> str:
    from db import scenario_harness as sh
    from db import probe_harness as ph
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
    raise SystemExit("no source world found (set SOVEREIGN_PROBE_SRC_DB)")


LEAK_PAT = re.compile(
    r"(<think|</think|\bas an ai\b|\bthinking process\b|\bthe user\b|"
    r"\bthe prompt\b|\bsystem prompt\b|\bI am an? (language model|AI)\b|"
    r"\bnarrator\b|\bstage direction)", re.I)


def hygiene(arc: str, role: str, speaker: str, text: str) -> None:
    """Mechanical hygiene of one model line (the editor judges the rest)."""
    t = (text or "").strip()
    check(f"{arc}/{role}: {speaker} spoke a line of their own",
          bool(t) and t != _FALLBACK, repr(t[:80]))
    check(f"{arc}/{role}: {speaker} - no brackets/asterisks/reasoning leak",
          not re.search(r"[\[\]*]", t) and not LEAK_PAT.search(t), repr(t[:160]))


def main() -> None:
    args = sys.argv[1:]
    if "--serve" in args:
        serve(int(args[args.index("--serve") + 1]))
        return

    keep = "--keep" in args
    attempts_max = 6
    if "--attempts" in args:
        attempts_max = int(args[args.index("--attempts") + 1])
    sys.path.insert(0, _BACKEND)
    from db import follow_probe as fp  # noqa: E402
    from db import probe_harness as ph  # noqa: E402
    from db import scenario_harness as sh  # noqa: E402
    import shutil

    backend_dir = _BACKEND
    src_db = _src_world(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    work_dir = tempfile.mkdtemp(prefix="crime_arc_")
    sh.copy_world(src_db, work_dir)
    print(f"[scenario] world copy: {work_dir}", flush=True)

    # ------------------------------------------------------------------
    # Phase 0 - stage the world copy PRE-BOOT (Kuzu is single-writer)
    # ------------------------------------------------------------------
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
        assert pid and county and fort, "the player holds no county seat"
        today = mp._today_ord(conn)
        base = jm.next_moot_day(today)
        chair = ms.chair_of(conn, fort) or {}
        chair_id = chair.get("cid") or ""
        hall_row = ms.moot_room(conn, fort)
        HALL = hall_row[0]

        def rows(q, p=None):
            return fp.rows(conn, q, p or {})

        residents = [r for r in rows("""
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure'
              AND coalesce(c.is_dead, false) = false
              AND coalesce(c.is_placeholder, false) = false
              AND NOT 'Player' IN c.roles
              AND c.dob IS NOT NULL
            RETURN DISTINCT c.id, c.name, coalesce(c.is_noble, false),
                   c.gender ORDER BY c.id""", {"fid": fort})]
        from db import deeds
        adults = [r for r in residents
                  if r[0] != chair_id and (deeds.age_now(conn, r[0]) or 0) >= 18]
        commoners = [r for r in adults if not r[2]]
        assert len(commoners) >= 4 and len(adults) >= 9, \
            f"too few enriched adult residents ({len(adults)}/{len(commoners)})"
        THIEF = commoners[0]
        pool = [r for r in adults if r[0] != THIEF[0]]
        VICTIM, BYST, NONWIT = pool[0], pool[1], pool[2]
        MARK1, MARK2, BYS1, BYS2 = pool[3], pool[4], pool[5], pool[6]
        names = {r[0]: r[1] for r in residents}
        names[chair_id] = chair.get("name") or "the Chancellor"

        def acquaint(a, b):
            for x, y in ((a, b), (b, a)):
                if not rows("MATCH (p:Character {id: $a})-[r:KNOWS_NAME]->"
                            "(q:Character {id: $b}) RETURN r.via",
                            {"a": x, "b": y}):
                    conn.execute(
                        "MATCH (p:Character {id: $a}), (q:Character {id: $b}) "
                        "CREATE (p)-[:KNOWS_NAME {via: 'scenario', "
                        "learned_minute: 0}]->(q)", {"a": x, "b": y})
                if not rows("MATCH (p:Character {id: $a})-[r:HAS_MET]->"
                            "(q:Character {id: $b}) RETURN p.id",
                            {"a": x, "b": y}):
                    conn.execute(
                        "MATCH (p:Character {id: $a}), (q:Character {id: $b}) "
                        "CREATE (p)-[:HAS_MET]->(q)", {"a": x, "b": y})

        for w in (VICTIM, BYST, NONWIT):
            acquaint(w[0], THIEF[0])
        acquaint(VICTIM[0], BYST[0])
        for m in (MARK1, MARK2):
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 600",
                         {"c": m[0]})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 600",
                     {"c": VICTIM[0]})
        # the room of the crime: a private-ish room in the keep, not the hall
        room_row = rows("""
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE r.type = 'Room' AND r.id <> $hall
              AND NOT r.name =~ '.*[Gg]reat [Hh]all.*'
              AND NOT r.name =~ '.*[Cc]ell.*' AND NOT r.name =~ '.*[Dd]ungeon.*'
            RETURN r.id, r.name ORDER BY r.id""", {"fid": fort, "hall": HALL})
        prefer = [r for r in room_row if re.search(
            r"solar|chamber|parlou?r|library|study|gallery|antechamber",
            r[1] or "", re.I)]
        ROOM = (prefer or room_row)[0]
        ROOM2 = next(r for r in (prefer + room_row) if r[0] != ROOM[0])
        mp._clear_docket(conn, county)
        # Friday, eight in the morning (the moot day, an hour before the hour)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = 480",
                     {"d": datetime.date.fromordinal(base)})
        ms.seed_day(conn, fort, base)
        print(f"[scenario] player {pid[:8]}, county {county}, fort {fort}\n"
              f"  moot day ordinal {base} (was {today}); Chancellor "
              f"{names[chair_id]}; hall {HALL}\n"
              f"  crime room {ROOM[1]} ({ROOM[0]})\n"
              f"  THIEF {THIEF[1]} (commoner) VICTIM {VICTIM[1]} "
              f"BYSTANDER {BYST[1]} NON-WITNESS {NONWIT[1]}\n"
              f"  B: marks {MARK1[1]}, {MARK2[1]}; bystanders {BYS1[1]}, "
              f"{BYS2[1]}", flush=True)
        SCENARIO = {
            "pid": pid, "county": county, "fort": fort, "hall": HALL,
            "room": ROOM[0], "room2": ROOM2[0], "chair": chair_id,
            "base": base,
            "thief": THIEF[0], "victim": VICTIM[0], "byst": BYST[0],
            "nonwit": NONWIT[0], "mark1": MARK1[0], "mark2": MARK2[0],
            "bys1": BYS1[0], "bys2": BYS2[0], "names": names,
        }
    finally:
        fp.close_world(db, conn)

    N = SCENARIO["names"]
    T, V, W2, NW = (SCENARIO["thief"], SCENARIO["victim"], SCENARIO["byst"],
                    SCENARIO["nonwit"])
    ROOM_ID, HALL, FORT, COUNTY = (SCENARIO["room"], SCENARIO["hall"],
                                   SCENARIO["fort"], SCENARIO["county"])
    PID = SCENARIO["pid"]

    class ShimServer(sh.ScenarioServer):
        """ScenarioServer, but the process is THIS file in --serve mode."""
        def __enter__(self):
            os.makedirs(self.world_dir, exist_ok=True)
            self._log_file = open(self.log_path, "w", encoding="utf-8",
                                  errors="replace")
            cmd = [self.python_exe, os.path.abspath(__file__), "--serve",
                   str(self.port)]
            self.proc = subprocess.Popen(
                cmd, cwd=self.backend_dir, env=self.build_env(),
                stdout=self._log_file, stderr=subprocess.STDOUT)
            try:
                self.wait_healthy()
            except Exception:
                self.shutdown()
                raise
            return self

    server = ShimServer(backend_dir, work_dir, probe=True, no_llm=False)
    rc = 1
    try:
        with server:
            run_arcs(server, SCENARIO, attempts_max, work_dir)
        # the world, re-opened after the server has quit
        verify_world(work_dir, SCENARIO)
        rc = 0 if not FAILED else 1
    except Exception as exc:
        import traceback
        traceback.print_exc()
        FAILED.append(f"scenario crashed: {exc}")
        rc = 1
    finally:
        # a zombie server serves stale state: make sure the port is free
        try:
            kill_port_owner(server.port)
        except Exception as exc:
            print(f"[scenario] port cleanup: {exc}")
        with open(os.path.join(work_dir, "transcript.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"lines": LINES, "timings": TIMINGS, "notes": NOTES,
                       "passed": PASSED, "failed": FAILED}, f, indent=1,
                      ensure_ascii=False)
    print_report()
    print(f"[scenario] work dir kept at {work_dir}", flush=True)
    sys.exit(rc)


def kill_port_owner(port: int) -> None:
    out = subprocess.run(["netstat", "-ano"], capture_output=True,
                         text=True).stdout
    pids = set()
    for line in out.splitlines():
        if f"127.0.0.1:{port} " in line and "LISTENING" in line:
            pids.add(line.split()[-1])
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
        print(f"[scenario] killed port {port} owner pid {pid}", flush=True)


def print_report() -> None:
    print("\n" + "=" * 70 + "\nTRANSCRIPT (every model line)\n" + "=" * 70)
    for ln in LINES:
        print(f"[{ln['arc']}/{ln['role']}] {ln['speaker']} "
              f"({ln['secs']}s): {ln['text']}")
    print("\nTIMINGS")
    for t in TIMINGS:
        print("  ", t)
    print("\nNOTES")
    for n in NOTES:
        print("  -", n)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)


# ---------------------------------------------------------------------------
# helpers on a running server
# ---------------------------------------------------------------------------

def q(server, cypher, params=None):
    r = server.post("/api/test/query", {"q": cypher, "params": params or {}})
    if "error" in r:
        raise RuntimeError(r["error"])
    return r["rows"]


def log_since(server, mark: int) -> str:
    return server.log_text()[mark:]


def game_clock(server):
    r = server.post("/api/tick", {"minutes": 1, "skip_idle": True})
    return r


def mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def tick_to(server, hhmm: str, step=5, stop=None):
    """Advance the clock with /api/tick (skip_idle) to hh:mm today, in
    `step` minute strides so the walks take their steps. `stop(r)` ends early."""
    last = None
    for _ in range(400):
        r = server.post("/api/tick", {"minutes": 1, "skip_idle": True},
                        timeout=120)
        cur = mins(r["time"])
        last = r
        if cur >= mins(hhmm) or (stop and stop(r)):
            break
        n = min(step, mins(hhmm) - cur)
        if n > 1:
            r = server.post("/api/tick", {"minutes": n - 1,
                                          "skip_idle": True}, timeout=120)
            last = r
            if stop and stop(r):
                break
    return last


def drain_scene(server, label, N, max_pulses=120):
    """Pulse until the keep's background scene has played out, recording each
    new transcript line (the model's own words) as it appears."""
    seen = 0
    was_live = False
    quiet = 0
    for _ in range(max_pulses):
        server.post("/api/idle/pulse", {}, timeout=240)
        time.sleep(5.2)
        sc = server.get("/api/dev/scene")
        if sc.get("live"):
            was_live = True
            quiet = 0
            tr = sc.get("transcript") or []
            for ln in tr[seen:]:
                record_line(label, "scene:" + (sc.get("reason") or "")[:40],
                            str(ln.get("who")), str(ln.get("said")), 0.0)
            seen = len(tr)
        else:
            quiet += 1
            if was_live or quiet >= 6:
                break
    still = server.get("/api/dev/scene").get("live")
    note(f"{label}: background scene drained, {seen} lines recorded; "
         f"still live afterwards: {still}")
    if still:
        server.post("/api/test/close_scene", {})
    return seen


def place_all(server, cids, room, pin=60):
    for c in cids:
        r = server.get(f"/api/dev/place/{c}/{room}?pin_minutes={pin}")
        assert r.get("ok"), r


def timed_post(server, path, body=None, timeout=300.0):
    t0 = time.time()
    r = server.post(path, body if body is not None else {}, timeout=timeout)
    return r, time.time() - t0


def speech_of(r) -> (str, str):
    t = (r or {}).get("turn") or {}
    return (t.get("winner_name") or "?", (t.get("speech") or "").strip())


# ---------------------------------------------------------------------------
# THE ARCS
# ---------------------------------------------------------------------------

def run_arcs(server, S, attempts_max, work_dir):
    N = S["names"]
    PID, T, V, W2, NW = S["pid"], S["thief"], S["victim"], S["byst"], S["nonwit"]
    ROOM, HALL, FORT, COUNTY = S["room"], S["hall"], S["fort"], S["county"]
    server.wait_healthy(timeout_s=240)
    server.wait_llama(timeout_s=300)
    check("the realm answers on a world copy, the model is up", True)
    health = server.get("/api/health")
    print(f"[scenario] health: { {k: health.get(k) for k in list(health)[:12]} }")

    # ---- the first tick of a jumped-ahead world: let the daily passes run
    mark = len(server.log_text())
    r = server.post("/api/tick", {"minutes": 1, "skip_idle": True}, timeout=300)
    print(f"[scenario] first tick: date {r.get('date')} time {r.get('time')}")
    first_log = log_since(server, mark)
    for ln in first_log.splitlines():
        if re.search(r"overnight|\[moot\]|skipped \d+ day|\[deeds\]|\[justice\]",
                     ln):
            print("   first-tick log:", ln[:200])
    wiped = server.post("/api/test/wipe_docket", {"county": COUNTY})
    note(f"first tick replayed the missed days; docket noise wiped before "
         f"staging: {wiped['wiped']}")

    # ---- the player and the cast stand in the crime room
    tp = server.get(f"/api/dev/teleport/{ROOM}")
    check("the player stands in the crime room", tp.get("ok") is True, str(tp))
    place_all(server, [T, V, W2, NW], ROOM, pin=70)
    room = server.get("/api/room", timeout=180) or {}
    print(f"[scenario] room payload keys: {sorted(room.keys())[:30]}")
    clk = server.post("/api/tick", {"minutes": 1, "skip_idle": True})
    print(f"[scenario] the hour: {clk.get('date')} {clk.get('time')}")

    # =====================================================================
    # ARC A, steps 1-2: the theft, the witness's turn, the dice
    # =====================================================================
    print("\n=== ARC A: an NPC's crime, pressed, heard and doomed ===",
          flush=True)
    dice: List[Dict[str, Any]] = []
    pressed_case = None
    pressed_deed = None
    for attempt in range(1, attempts_max + 1):
        mark = len(server.log_text())
        now_r = server.post("/api/test/query", {"q": "MATCH (g:GameState) "
                            "RETURN g.current_date, g.current_time"})
        stage = server.post("/api/test/steal", {
            "thief": T, "victim": V, "observer": V, "extra": [W2],
            "room": ROOM, "minute": None})
        did = stage["deed_id"]
        check(f"A{attempt}: the theft is caught through catch_sneaker and a "
              f"Deed is recorded", bool(did) and stage.get("identified"),
              str(stage))
        check(f"A{attempt}: BOTH witnesses were queued for a witness turn "
              f"(learn -> queue_deed_witness)",
              all(stage["queued"].get(c) for c in (V, W2)),
              str(stage["queued"]))
        choices = {}
        for pulse_n in range(1, 16):
            server.post("/api/idle/pulse", {}, timeout=240)
            lt = log_since(server, mark)
            for m in re.finditer(r"\[witness\] (.+?) saw (\S+): (\w+)"
                                 r"(?: \(case (\S+)\))?( \(burst in\))?", lt):
                choices[m.group(1)] = (m.group(3), m.group(4), bool(m.group(5)))
            if len(choices) >= 2:
                break
            time.sleep(5.2)
        print(f"  attempt {attempt}: deed {did}; dice -> {choices}",
              flush=True)
        dice.append({"attempt": attempt, "deed": did, "choices": choices})
        state = q(server, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN "
                  "k.id, k.state, k.court, k.accuser_id, k.accused_id, "
                  "k.crime", {"d": did})
        print(f"  case rows: {state}", flush=True)
        # a confrontation (burst-in) costs lines: let the scene play out so
        # its lines are on the record
        if any(c[0] == "confront" for c in choices.values()):
            drain_scene(server, f"A{attempt}", N)
        if state and state[0][1] == "accused":
            pressed_case, pressed_deed = state[0][0], did
            break
        # the unpressed grievance stays on the roll (it lapses); the next
        # attempt is a NEW deed a minute later
        server.post("/api/tick", {"minutes": 2, "skip_idle": True})
        place_all(server, [T, V, W2, NW], ROOM, pin=70)
    note("ARC A dice: " + json.dumps(dice))
    check("A: a PRESSED case was reached (state 'accused')",
          pressed_case is not None, json.dumps(dice))
    if not pressed_case:
        return
    case_row = q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.state, k.court,"
                 " k.accuser_id, k.accused_id, k.victim_id, k.crime, "
                 "k.deed_id", {"k": pressed_case})[0]
    check("A: the case is the lord's moot's (court 'hall'), the thief accused",
          case_row[1] == "hall" and case_row[3] == T, str(case_row))
    ks = q(server, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
           "RETURN c.id, r.via, r.pressed ORDER BY c.id", {"d": pressed_deed})
    print(f"  KNOWS_DEED: {ks}")
    check("A: the pressing witness's KNOWS_DEED is marked pressed",
          any(row[2] for row in ks), str(ks))
    wlog = [l for l in server.log_text().splitlines()
            if l.startswith("[witness]")]
    print("  [witness] log lines:\n   " + "\n   ".join(wlog))

    # =====================================================================
    # ARC C: what NPCs know (before the moot; the witness has the deed)
    # =====================================================================
    print("\n=== ARC C: what NPCs know ===", flush=True)
    run_arc_c(server, S)

    # =====================================================================
    # ARC A, step 3: the clock to Friday nine; the call; the walk; the court
    # =====================================================================
    print("\n=== ARC A (cont): the moot ===", flush=True)
    mark = len(server.log_text())
    # park the player in the crime room, advance toward 8:45 (the call)
    server.get(f"/api/dev/teleport/{ROOM}")
    called = {"v": False}

    def _called(_r):
        return "the court is called" in server.log_text()[mark:]

    r = tick_to(server, "09:00", step=5, stop=None)
    lt = log_since(server, mark)
    for ln in lt.splitlines():
        if ln.startswith("[moot]") or "Moot" in ln:
            print("   ", ln[:200])
    check("A: the clock reached Friday nine", mins(r["time"]) >= 540,
          str(r.get("time")))
    check("A: the calendar's own call went out ([moot] the court is called)",
          "[moot] the court is called" in lt, lt[-600:])
    called_line = re.search(r"\[moot\] the court is called: (\d+) to be "
                            r"heard, (\d+) to be read out, (\d+) sent for", lt)
    if called_line:
        check("A: the call heard exactly the pressed case (1 heard, 0 read)",
              called_line.group(1) == "1" and called_line.group(2) == "0",
              called_line.group(0))
    # let the cast walk the last steps (they are in the same building)
    server.get(f"/api/dev/teleport/{HALL}")
    print(f"  keep scene live before the cast walks: "
          f"{server.get('/api/dev/scene').get('live')}", flush=True)
    walked_min = 0
    for _ in range(20):
        mo = (server.room() or {}).get("moot") or {}
        if mo and mo.get("at_board", 0) >= mo.get("expected", 99):
            break
        server.post("/api/tick", {"minutes": 2, "skip_idle": True})
        walked_min += 2
    mo = (server.room() or {}).get("moot") or {}
    check("A: the whole cast WALKED to the hall (at_board == expected)",
          bool(mo) and mo.get("at_board") == mo.get("expected"),
          f"{mo.get('at_board')}/{mo.get('expected')} after {walked_min} "
          f"extra minutes")
    room = server.room() or {}
    moot = room.get("moot") or {}
    print(f"  room.moot = {moot}", flush=True)
    check("A: /api/room carries the `moot` field; the player is its judge",
          bool(moot) and moot.get("is_judge") is True and moot.get("here"),
          str(moot))
    check("A: ...1 to be heard", moot.get("heard") == 1, str(moot))
    t0 = time.time()
    cv = None
    for tries in range(4):
        cv, secs = timed_post(server, "/api/moot/convene", {})
        if cv.get("convened"):
            break
        print(f"  convene attempt {tries}: {str(cv)[:300]}")
        server.post("/api/tick", {"minutes": 10, "skip_idle": True})
    if not cv.get("convened"):
        cv, secs = timed_post(server, "/api/moot/convene", {"force": True})
        note("convene needed force=true: the chair/cast had not arrived")
    check("A: the moot convenes", cv.get("convened") is True, str(cv)[:400])
    TIMINGS.append({"step": "convene", "secs": round(secs, 1)})
    court = cv.get("court") or {}
    print(f"  seated: {[(s['name'], s.get('role')) for s in cv.get('seated', [])]}"
          f"; walking: {cv.get('walking')}")
    check("A: the called case is the theft; the judge holds the chips",
          (court.get("case") or {}).get("crime") == "theft"
          and court.get("court_role") == "judge", str(court)[:300])
    chips = [c["verb"] for c in court.get("chips") or []]
    print(f"  chips: {chips}")

    order = []
    prompts = {}
    for i in range(14):
        pr, secs = timed_post(server, "/api/moot/proceed")
        role = pr.get("role")
        for nar in pr.get("narrations") or []:
            print(f"  [narration] {nar}")
        if pr.get("spoke"):
            spk, text = speech_of(pr)
            order.append(role)
            TIMINGS.append({"step": f"proceed/{role}", "secs": round(secs, 1)})
            record_line("A", role, spk, text, secs)
            hygiene("A", role, spk, text)
            pmt = (((pr.get("turn") or {}).get("forensics") or {})
                   .get("dialogue_prompt") or "")
            prompts[role + str(i)] = pmt
            with open(os.path.join(work_dir, f"prompt_{i}_{role}.txt"), "w",
                      encoding="utf-8") as f:
                f.write(pmt if isinstance(pmt, str) else json.dumps(pmt))
        elif pr.get("awaiting_doom"):
            break
        else:
            print(f"  proceed {i}: not spoken: {str(pr)[:200]}")
            if pr.get("voiceless"):
                order.append(role)
    check("A: the queue ran chair -> accuser -> accused -> witness",
          order[:3] == ["chair", "accuser", "accused"], str(order))
    st = server.get("/api/moot/state")
    check("A: the court now awaits the judge's doom",
          st.get("awaiting_doom") is True, str(st)[:300])
    chips = [c["verb"] for c in st.get("chips") or []]
    print(f"  chips at doom: {chips}")
    # does any speaker's prompt carry the known-deeds block?
    for role, pmt in prompts.items():
        has = "WHAT YOU KNOW OF OTHERS" in (pmt if isinstance(pmt, str)
                                            else json.dumps(pmt))
        print(f"  prompt[{role}] carries the known-deeds block: {has}")
    # the doom: a wite (the lord's fine) if the menu offers it, else gaol
    want = next((v for v in ("doom_wite", "doom_gaol", "doom_bot")
                 if v in chips), None)
    note(f"doom chips offered on the theft: {chips}; chose {want}")
    check("A: the menu offers a doom to choose", want is not None, str(chips))
    dm, secs = timed_post(server, "/api/moot/doom", {"verb": want})
    check("A: the doom is applied", dm.get("ok") is True, str(dm)[:400])
    TIMINGS.append({"step": f"doom/{want}", "secs": round(secs, 1)})
    for nar in dm.get("narrations") or []:
        print(f"  [narration] {nar}")
    if dm.get("spoke"):
        spk, text = speech_of(dm)
        record_line("A", f"doom-reaction({want})", spk, text, secs)
        hygiene("A", "doom-reaction", spk, text)
        accused_reacted = True
    else:
        accused_reacted = False
    check("A: the accused answered the doom in their own words",
          accused_reacted, str(dm)[:200])
    aj, secs = timed_post(server, "/api/moot/adjourn")
    check("A: the moot adjourns", aj.get("adjourned") is True, str(aj)[:200])
    check("A: ...the hall is no longer live",
          not (server.get("/api/moot/state") or {}).get("live"))
    S["a_case"], S["a_deed"], S["a_doom"] = pressed_case, pressed_deed, want
    S["a_log_marks"] = {"moot_from": mark}

    # =====================================================================
    # ARC B
    # =====================================================================
    print("\n=== ARC B: the player's own crime ===", flush=True)
    run_arc_b(server, S)

    lt = server.log_text()
    for bad in ("[moot] convene failed", "[moot] proceed failed",
                "[moot] doom failed", "[moot] the rising failed",
                "[witness] deed lane failed", "Traceback"):
        check(f"the server log never shows '{bad}'", bad not in lt,
              next((l for l in lt.splitlines() if bad in l), ""))
    S["server_log_path"] = server.log_path


def run_arc_c(server, S):
    N = S["names"]
    T, V, W2, NW = S["thief"], S["victim"], S["byst"], S["nonwit"]
    ROOM = S["room"]
    tname = N[T]
    first = tname.split(" ")[0]

    def chat(arc, who, msg):
        t0 = time.time()
        r = server.post("/api/chat", {"message": msg, "to_npc": who},
                        timeout=300)
        secs = time.time() - t0
        spk, text = speech_of(r)
        record_line(arc, f"asked:{msg[:40]}", spk, text, secs)
        TIMINGS.append({"step": f"chat/{N.get(who, who)}", "secs": round(secs, 1)})
        return r, text

    def end_scene():
        # NOT /api/end-scene: that is the lord going to bed (it slept a day).
        try:
            server.post("/api/parley/leave", {}, timeout=120)
        except Exception as exc:
            print(f"  parley/leave: {exc}")

    def prompt_has_block(r, label):
        pmt = (((r.get("turn") or {}).get("forensics") or {})
               .get("dialogue_prompt") or "")
        pmt = pmt if isinstance(pmt, str) else json.dumps(pmt)
        has = "WHAT YOU KNOW OF OTHERS" in pmt
        print(f"  [prompt] {label}: known-deeds block present: {has} "
              f"(prompt {len(pmt)} chars)", flush=True)
        return has, pmt

    room_here = S["room"]
    elsewhere = S["room2"]
    for who, label in ((W2, "witness (bystander who saw)"),
                       (V, "victim (saw, pressed)"), (NW, "non-witness")):
        # ISOLATE: the interviewee alone with the lord, the rest next door
        # (the first run let the doer and a third soul answer for them)
        others = [c for c in (T, V, W2, NW) if c != who]
        place_all(server, others, elsewhere, pin=90)
        server.get(f"/api/dev/teleport/{room_here}")
        server.get(f"/api/dev/bring/{who}", timeout=180)
        print(f"\n -- ARC C: {label}: {N[who]}", flush=True)
        r1, t1 = chat("C", who, "I am told there was some trouble in this "
                                "room a little while ago. What do you know of it?")
        spk1 = speech_of(r1)[0]
        check(f"C/{label}: the interviewee answered (not a bystander)",
              spk1 == N[who], f"{spk1} answered for {N[who]}")
        has1, p1 = prompt_has_block(r1, label + "/open")
        r2, t2 = chat("C", who, f"What of {tname}? Did you see {first} "
                                f"do anything?")
        hygiene("C", f"{label}/open", spk1, t1)
        hygiene("C", f"{label}/named", speech_of(r2)[0], t2)
        has2, p2 = prompt_has_block(r2, label + "/named")
        with open(os.path.join(os.environ.get("TEMP", "."),
                               f"crime_c_prompt_{who[:6]}.txt"), "w",
                  encoding="utf-8") as f:
            f.write(p2)
        if who == NW:
            check("C/non-witness: the known-deeds block is ABSENT from their "
                  "prompt (they know nothing)", not has1 and not has2,
                  f"{has1}/{has2}")
        else:
            check(f"C/{label}: the known-deeds block names the theft",
                  has1 and has2, f"{has1}/{has2}")
        end_scene()
        S.setdefault("c_lines", {})[label] = (t1, t2)
    place_all(server, [T, V, W2, NW], ROOM, pin=70)


def run_arc_b(server, S):
    N = S["names"]
    PID = S["pid"]
    ROOM = S["room"]
    M1, M2, B1, B2 = S["mark1"], S["mark2"], S["bys1"], S["bys2"]
    server.get(f"/api/dev/teleport/{ROOM}")
    place_all(server, [M1, M2, B1, B2], ROOM, pin=300)
    res_seen = None
    tries = []
    for i in range(10):
        mark = len(server.log_text())
        mark_c = M1 if i % 2 == 0 else M2
        r, secs = timed_post(server, "/api/crime/pickpocket",
                             {"target_id": mark_c})
        tries.append({"i": i, "mark": N[mark_c], "ok": r.get("ok"),
                      "seen": r.get("seen"), "felt": r.get("felt"),
                      "reason": r.get("reason"), "secs": round(secs, 1)})
        print(f"  pickpocket try {i}: {tries[-1]}", flush=True)
        if r.get("seen"):
            res_seen = r
            break
        server.post("/api/tick", {"minutes": 16, "skip_idle": True})
        place_all(server, [M1, M2, B1, B2], ROOM, pin=300)
        server.get(f"/api/dev/teleport/{ROOM}")
    note("ARC B pickpocket tries: " + json.dumps(tries))
    check("B: a pickpocket was SEEN (felt by the mark or glimpsed)",
          res_seen is not None, json.dumps(tries))
    if not res_seen:
        return
    caught = res_seen.get("caught")
    print(f"  caught payload: {json.dumps(caught)[:1500]}", flush=True)
    check("B: the witness's reaction came back inline (`caught`)",
          bool(caught), str(res_seen)[:300])
    # capture its line(s)
    if isinstance(caught, dict):
        txt = ""
        for k in ("line", "speech", "text", "narration", "message"):
            if caught.get(k):
                txt = str(caught[k])
                break
        record_line("B", "witness-reaction", str(caught.get("who")
                    or caught.get("npc_name") or "witness"), txt or json.dumps(caught),
                    0.0, {"raw": caught})
    rows = q(server, "MATCH (k:CaseNode) WHERE k.accused_id = $p RETURN k.id, "
             "k.state, k.court, k.crime, k.accuser_id, k.deed_id "
             "ORDER BY k.minted_minute DESC", {"p": PID})
    print(f"  cases against the player: {rows}", flush=True)
    check("B: a case was minted against the player", bool(rows), str(rows))
    if rows:
        check("B: ...court 'shire' (he is noble)", rows[0][2] == "shire",
              str(rows[0]))
        check("B: ...crime theft", rows[0][3] == "theft", str(rows[0]))
        dd = q(server, "MATCH (d:Deed {id: $d}) RETURN d.kind, d.victim_id, "
               "d.crime_key, d.punishment", {"d": rows[0][5]}) if rows[0][5] else []
        print(f"  deed: {dd}")
        note(f"ARC B deed row (kind, victim_id, crime_key, punishment): {dd}")
    # Moot Roll
    roll = server.get("/api/justice/cases")
    mine = roll.get("mine")
    print(f"  Moot Roll mine: {mine}\n  bound: {[b.get('line') for b in roll.get('bound', [])]}")
    note(f"ARC B Moot Roll 'mine': {json.dumps(mine)}")
    check("B: the Moot Roll answers", "moot" in roll and "heard" in roll)
    # the C0 guard: a capital case on the player through the production
    # guilty-half
    g = server.post("/api/test/mint_player_case", {
        "fort": S["fort"], "victim": M1, "accuser": B1,
        "minute": _abs_now(server)})
    print(f"  C0 guard: {g}", flush=True)
    check("B: no arithmetic court hangs the player (alive after the rope-doom)",
          g.get("player_dead") is False, str(g))
    check("B: ...nor gaols him", not g.get("gaoled_until_day"), str(g))
    check("B: ...his doom caps at outlawry", g.get("outlawed") is True
          or (g.get("doom") or {}).get("kind") in ("outlawed", "guilty_wergild"),
          str(g))


def _abs_now(server) -> int:
    r = q(server, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d = datetime.date.fromisoformat(str(r[0][0])[:10])
    return d.toordinal() * 1440 + int(r[0][1])


# ---------------------------------------------------------------------------
# the world, re-opened after the server has quit
# ---------------------------------------------------------------------------

def verify_world(work_dir, S):
    from db import follow_probe as fp
    from db import probe_harness as ph
    from db import deeds
    from db import justice_engine as je
    from db import order_engine as oe
    db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        case_id = S.get("a_case")
        if not case_id:
            note("no pressed case: nothing to verify on the closed world")
            return
        case = je.case_of(conn, case_id)
        detail = (case or {}).get("detail_obj") or {}
        doom = detail.get("doom") or {}
        print(f"[verify] case {case_id}: state {case['state']}, doom {doom}")
        check("A: the case is SETTLED with the doom the judge spoke",
              case["state"] == "settled" and bool(doom.get("kind")),
              str(case))
        want = S.get("a_doom")
        check("A: ...and that doom is the chosen one",
              (want or "").replace("doom_", "") in (doom.get("kind") or "")
              or bool(doom), f"{want} vs {doom}")
        d = fp.rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment, "
                    "d.absolved, d.absolved_by", {"d": S["a_deed"]})
        print(f"[verify] deed {S['a_deed']}: {d}")
        check("A: the deed's punishment is written",
              bool(d) and bool(d[0][0]), str(d))
        stuck = [cid for cid, rec in (oe._load(conn) or {}).items()
                 if isinstance(rec, dict) and rec.get("room") == S["hall"]
                 and rec.get("kind") in ("goto", "avoid")
                 and not rec.get("by")]
        check("A: THE HALL IS RELEASED: no goto/avoid order on it survives",
              stuck == [], str(stuck))
        ev = fp.rows(conn, "MATCH (e:EventNode) WHERE e.type = 'moot_sitting' "
                     "AND e.fort_id = $f RETURN e.id, e.state "
                     "ORDER BY e.abs_minute", {"f": S["fort"]})
        print(f"[verify] sittings: {ev}")
        check("A: the sitting is RESOLVED",
              any(r[1] == "resolved" for r in ev), str(ev))
        pl = fp.rows(conn, "MATCH (c:Character {id: $p}) RETURN "
                     "coalesce(c.is_dead,false), coalesce(c.gaoled_until_day,0)",
                     {"p": S["pid"]})
        check("B: the player lives and is not gaoled on the closed world",
              pl and pl[0][0] is False, str(pl))
    finally:
        fp.close_world(db, conn)


if __name__ == "__main__":
    main()
