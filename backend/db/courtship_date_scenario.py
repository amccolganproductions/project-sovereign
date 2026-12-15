"""LIVE courtship-date scenario - one date to its close, then a quit mid-date.
The real model, real HTTP, no browser. Never port 8000.

WHAT IT DRIVES (10-06, courtship bookkeeping):
  PHASE A - a courtship date in a room the lord is NOT in, pulsed until the
            scene closes. Reports every line as the monitor logged it, every
            turn's ACTS (is there an `offer`?), how the scene ended, the
            `[romance]` lines (close_date ran? the verdict?), how many times
            the date lane said "date due but not the moment", and the arc's
            next date afterwards.
  PHASE B - a SECOND date (another pair) is started and the backend is QUIT
            (POST /api/quit - the real exit path) once it has real lines.
            Afterwards the world copy is opened offline: the date's bookkeeping
            must have been settled by the exit (npc_scene.close_for_exit), the
            arc no longer parked on the same date number.

IT IS EVIDENCE, NOT A VERDICT ON THE MODEL'S CHOICES. What is asserted is the
machinery.

Needs llama-server on :8080. If it does not answer, a MAIN-checkout backend (on
its own world copy) is booted first to hold llama up (a worktree has no
backend/ai to launch it from); the scenario backend (this checkout's code,
another world copy) shares it.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\courtship_date_scenario.py
        [--pulses 150] [--world <world dir name>] [--work <dir>] [--skip-quit]
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402
from db.scene_walk_scenario import (  # noqa: E402
    _acts_text, _dialogue_turns, _listening, _llama_up)

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pulses", type=int, default=150)
    ap.add_argument("--world", default="netherbyholt-192068")
    ap.add_argument("--work", default="")
    ap.add_argument("--skip-quit", action="store_true")
    ap.add_argument("--nudge", action="store_true",
                    help="start the hunt with the probe nudge lever (its "
                         "canned 'My lord - a word' opening is the lever's, "
                         "not the game's). Default: let the pump's DATE LANE "
                         "send the courter, as the game does.")
    ap.add_argument("--room-name", default="great hall")
    args = ap.parse_args()

    if _listening(8000):
        print("SKIP: something is listening on :8000 - the game may be "
              "running. The scenario does not run beside it.", flush=True)
        return 0

    backend_dir = _BACKEND
    main_root = sh.find_main_checkout(backend_dir)
    main_backend = os.path.join(main_root, "backend")
    src_world = os.path.join(main_backend, "worlds", args.world)
    if not os.path.isdir(src_world):
        print(f"SKIP: no such world {src_world}", flush=True)
        return 0
    work = (os.path.abspath(args.work) if args.work
            else tempfile.mkdtemp(prefix="courtship_date_scn_"))
    os.makedirs(work, exist_ok=True)
    print(f"[scenario] code under test: {backend_dir}\n"
          f"[scenario] world (COPY of {src_world}) in {work}", flush=True)
    w_scn = sh.copy_world(src_world, os.path.join(work, "scn"))
    w_llm = None

    # --- phase 0: pick pairs and stage the substrate, offline ---------------
    db, conn = ph.open_world(os.path.join(w_scn, "world.kuzu"))
    pairs: List[Dict[str, str]] = []
    chain: Optional[List[str]] = None
    date_room: Optional[str] = None
    try:
        from db import drama_engine as de
        from db import romance_engine as re_
        pid, fort = ph.world_ids(conn)
        today = de.date_of_abs(de.now_abs(conn))
        rr = ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure'
              AND coalesce(c.is_placeholder, false) = false
              AND coalesce(c.is_dead, false) = false
              AND NOT 'Player' IN c.roles
            RETURN DISTINCT c.id, c.name, c.gender, c.dob ORDER BY c.id""",
                     {"f": fort})

        def age_of(dob):
            try:
                return (today - dob).days / 365.25
            except Exception:
                return None

        grown = [(r[0], r[1], r[2]) for r in rr
                 if 20 <= (age_of(r[3]) or 0) <= 55]
        men = [g for g in grown if (g[2] or "").lower().startswith("m")]
        women = [g for g in grown if (g[2] or "").lower().startswith("f")]
        try:
            from db.household_generator import _close_kin
        except Exception:
            _close_kin = None

        def fit(a, b):
            if a[0] == b[0]:
                return False
            try:
                if re_._pair_barred(conn, a[0], b[0]):
                    return False
                if _close_kin and _close_kin(conn, a[0], b[0]):
                    return False
            except Exception:
                return False
            return True

        used = set()
        for m_ in men:
            for w_ in women:
                if m_[0] in used or w_[0] in used:
                    continue
                if fit(m_, w_) and len(pairs) < 6:
                    pairs.append({"a": m_[0], "an": m_[1],
                                  "b": w_[0], "bn": w_[1]})
                    used |= {m_[0], w_[0]}
        if len(pairs) < 2:
            for i, x in enumerate(grown):
                for y in grown[i + 1:]:
                    if x[0] in used or y[0] in used:
                        continue
                    if fit(x, y) and len(pairs) < 6:
                        pairs.append({"a": x[0], "an": x[1],
                                      "b": y[0], "bn": y[1]})
                        used |= {x[0], y[0]}
        chain = ph.fort_room_chain(conn, fort, want=5)
        _hall = ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE b.type = 'Structure' AND r.type = 'Room'
              AND lower(r.name) CONTAINS $n
            RETURN r.id, r.name ORDER BY r.id""",
                        {"f": fort, "n": (args.room_name or "").lower()})
        if _hall:
            date_room = _hall[0][0]
            print(f"[scenario] the date room: {_hall[0][1]} ({date_room})",
                  flush=True)
        check("substrate: pairs of enriched adult residents and a room chain",
              bool(pairs) and bool(chain), f"pairs={len(pairs)} chain={chain}")
        if not pairs or not chain:
            return 1
        for p in pairs:
            for x, y, score in ((p["a"], p["b"], 60), (p["b"], p["a"], 40)):
                if not ph.rows(conn, "MATCH (a:Character {id: $a})-[r:HAS_MET]"
                                     "->(b:Character {id: $b}) RETURN r",
                               {"a": x, "b": y}):
                    conn.execute("MATCH (a:Character {id: $a}), "
                                 "(b:Character {id: $b}) "
                                 "CREATE (a)-[:HAS_MET]->(b)",
                                 {"a": x, "b": y})
                if ph.rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]"
                                 "->(b:Character {id: $b}) RETURN r.score",
                           {"a": x, "b": y}):
                    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]"
                                 "->(b:Character {id: $b}) SET r.score = $s",
                                 {"a": x, "b": y, "s": score})
                else:
                    conn.execute("MATCH (a:Character {id: $a}), "
                                 "(b:Character {id: $b}) CREATE (a)-[:"
                                 "OPINION_OF {score: $s}]->(b)",
                                 {"a": x, "b": y, "s": score})
        conn.execute("MATCH (g:GameState) SET g.current_time = 600")
    finally:
        ph.close_world(db, conn)

    R0 = date_room or chain[0]
    R_FAR = chain[-1] if chain[-1] != R0 else chain[0]
    extra_env = {"SOVEREIGN_PROMPT_LOG_DIR": work}
    holder = None
    srv_cm = None
    srv_log_path = None
    quit_done = False
    try:
        if _llama_up():
            print("[scenario] llama-server already answers on :8080", flush=True)
        else:
            w_llm = sh.copy_world(src_world, os.path.join(work, "llm"))
            print("[scenario] llama is down: booting a MAIN-checkout backend "
                  "(its own world copy) to hold it up...", flush=True)
            holder = sh.ScenarioServer(main_backend, w_llm, probe=False,
                                       no_llm=False, extra_env=extra_env)
            holder.__enter__()
            holder.wait_llama(timeout_s=420.0)
        check("the dialogue model is ready (llama /v1/models)", _llama_up())

        srv_cm = sh.ScenarioServer(backend_dir, w_scn, probe=True,
                                   no_llm=False, extra_env=extra_env)
        server = srv_cm.__enter__()
        srv_log_path = server.log_path
        check("the realm answers on a world copy", True)
        server.wait_llama(timeout_s=300.0)
        server.room()
        server.get(f"/api/dev/teleport/{R_FAR}")

        def romance_arcs():
            try:
                return server.get("/api/dev/romance").get("arcs") or []
            except Exception:
                return []

        def scene():
            try:
                return server.get("/api/dev/scene")
            except Exception:
                return {"live": False}

        def begin(p):
            """Stage pair p in R0 and arm its first date."""
            server.get(f"/api/dev/place/{p['a']}/{R0}")
            server.get(f"/api/dev/place/{p['b']}/{R0}")
            res = server.post(f"/api/dev/romance/start?a={p['a']}&b={p['b']}",
                              None)
            return bool(res) and not res.get("refused")

        def nudge_seek(p):
            res_ = None
            for _try in range(8):
                res_ = server.nudge(p["a"], "seek_person", p["b"])
                if not (res_ or {}).get("throttled"):
                    return res_
                time.sleep(5.2)
            return res_

        # =================================================================
        # PHASE A - one date to its close
        # =================================================================
        print("\n================ PHASE A: ONE DATE TO ITS CLOSE "
              "================", flush=True)
        pa = None
        for p in pairs:
            if begin(p):
                pa = p
                break
            print(f"[scenario] arc refused for {p['an']} / {p['bn']}; next",
                  flush=True)
        check("a courtship arc was begun", pa is not None)
        if not pa:
            return 1
        print(f"[scenario] the date: {pa['an']} courts {pa['bn']} in {R0}; "
              f"the lord stands in {R_FAR}", flush=True)
        log_before = len(server.log_text().splitlines())
        if args.nudge:
            nudge_seek(pa)

        seq = 0
        rows: List[Dict[str, Any]] = []
        opened = False
        closed_at = None
        n = 0
        t_end = time.monotonic() + 25 * 60
        while n < args.pulses and time.monotonic() < t_end:
            r = server.post("/api/idle/pulse", {}, timeout=240.0)
            if r.get("throttled"):
                time.sleep(1.0)
                continue
            n += 1
            lg = server.idle_log(seq)
            seq = lg.get("seq", seq)
            for e in [e for e in (lg.get("entries") or [])
                      if e.get("kind") == "scene"]:
                rows.append(e)
                ap_ = e.get("applied") or ""
                if ap_ == "scene:open":
                    opened = True
                txt = (e.get("doing") or "").strip()
                print(f"[pulse {n:3}] {e.get('name')}: {ap_} | {txt[:300]}",
                      flush=True)
                if ap_ == "scene:close":
                    closed_at = n
            if opened and closed_at is not None:
                break
        # a few quiet pulses so the close's bookkeeping lands before we read
        for _ in range(2):
            server.post("/api/idle/pulse", {}, timeout=240.0)
            time.sleep(1.0)

        log_text = server.log_text()
        a_lines = log_text.splitlines()[log_before:]
        turns = _dialogue_turns("\n".join(a_lines))
        print("\n---------------- PHASE A EVIDENCE ----------------", flush=True)
        print(f"pulses driven: {n}   scene turns generated: {len(turns)}",
              flush=True)
        print("\nEVERY DATE TURN (speech and acts, from the model's raw JSON):",
              flush=True)
        offers = 0
        for i, t in enumerate(turns, 1):
            acts = _acts_text(t)
            offers += sum(1 for a in (t.get("acts") or [])
                          if isinstance(a, dict)
                          and str(a.get("verb")) == "offer")
            print(f"  turn {i:2}: acts=[{acts}]  speech="
                  f"{(t.get('speech') or '').strip()!r}", flush=True)
        walk_lines = [ln for ln in a_lines if ln.startswith("[scene]")
                      and any(k in ln for k in ("leads", "come into",
                                                "would have the other walk",
                                                "went nowhere", "failed"))]
        print("\nTHE WALK'S LIFE:", flush=True)
        for ln in walk_lines:
            print("  " + ln[:230], flush=True)
        scene_lines = [ln for ln in a_lines if ln.startswith("[scene]")
                       and ("falls into talk" in ln or "ends" in ln
                            or "lines)" in ln)]
        print("\nSCENE OPEN / CLOSE (server log):", flush=True)
        for ln in scene_lines:
            print("  " + ln[:230], flush=True)
        rom_lines = [ln for ln in a_lines if ln.startswith("[romance]")]
        print("\n[romance] LINES (server log):", flush=True)
        for ln in rom_lines:
            print("  " + ln[:230], flush=True)
        print("\nTHE LANE'S HUNT ([actor] seek_person lines):", flush=True)
        for ln in a_lines:
            if ln.startswith("[actor]") and "seek_person" in ln:
                print("  " + ln[:230], flush=True)
        due_n = sum(1 for ln in rom_lines
                    if "date due but not the moment" in ln)
        real_lines = sum(1 for e in rows if e.get("applied") == "scene:line")
        print(f"\nOFFER ACTS in the date: {offers}   spoken lines: {real_lines}"
              f"   'date due but not the moment' lines: {due_n}", flush=True)
        arcs = romance_arcs()
        arc = next((x for x in arcs if x.get("courter")
                    and pa["an"] in str(x.get("courter"))), None)
        print(f"ARC AFTER THE DATE: {json.dumps(arc, default=str)[:600]}",
              flush=True)

        check("the date opened as a scene and produced real lines",
              opened and real_lines >= 2, f"opened={opened} lines={real_lines}")
        check("the scene CLOSED on its own (the date ran to its end)",
              closed_at is not None, f"pulses={n}")
        check("close_date ran: a '[romance] date N of ...' close line",
              any(re.match(r"\[romance\] date \d+ of ", ln)
                  for ln in rom_lines))
        check("the date lane did NOT spam while it played (<= 4 'date due but "
              "not the moment' lines in the whole run)", due_n <= 4,
              f"{due_n}")
        if arc is not None:
            if arc.get("state") == "active":
                check("the arc's NEXT date is set (undecided: it is in the "
                      "future, not due this pulse)",
                      arc.get("next_date_min") is not None
                      and not any("date due but not the moment" in ln
                                  for ln in rom_lines[-1:]),
                      str(arc))
            else:
                check("the arc concluded (lovers / rebuffed)",
                      arc.get("outcome") in ("lovers", "rebuffed"),
                      str(arc))

        # =================================================================
        # PHASE B - quit mid-date
        # =================================================================
        if args.skip_quit:
            print("\n(--skip-quit: phase B not run)", flush=True)
        else:
            print("\n================ PHASE B: QUIT MID-DATE "
                  "================", flush=True)
            pb = None
            for p in pairs:
                if p is pa:
                    continue
                if begin(p):
                    pb = p
                    break
            check("a second courtship arc was begun for the quit test",
                  pb is not None)
            if pb:
                arcs_b = romance_arcs()
                arc_b0 = next((x for x in arcs_b if x.get("courter")
                               and pb["an"] in str(x.get("courter"))), {})
                print(f"[scenario] the second date: {pb['an']} courts "
                      f"{pb['bn']}; arc before: dates={arc_b0.get('dates')} "
                      f"next_date_min={arc_b0.get('next_date_min')}",
                      flush=True)
                if args.nudge:
                    nudge_seek(pb)
                got = False
                m_ = 0
                t_end2 = time.monotonic() + 10 * 60
                while m_ < 120 and time.monotonic() < t_end2:
                    r = server.post("/api/idle/pulse", {}, timeout=240.0)
                    if r.get("throttled"):
                        time.sleep(1.0)
                        continue
                    m_ += 1
                    sc = scene()
                    if sc.get("live") and len(sc.get("transcript") or []) >= 5:
                        got = True
                        print(f"[scenario] second date live with "
                              f"{len(sc['transcript'])} transcript entries "
                              f"after {m_} pulses; QUITTING NOW.", flush=True)
                        for w, t in [(x['who'], x['said'])
                                     for x in sc['transcript']]:
                            print(f"    {w}: {str(t)[:200]}", flush=True)
                        break
                check("a second date reached real lines before the quit",
                      got, f"pulses={m_}")
                if got:
                    srv_cm.__exit__(None, None, None)     # POST /api/quit
                    quit_done = True
                    time.sleep(2.0)
                    qlog = ""
                    try:
                        with open(srv_log_path, "r", encoding="utf-8",
                                  errors="replace") as fh:
                            qlog = fh.read()
                    except Exception as exc:
                        print(f"[scenario] could not read the log: {exc}")
                    tail = qlog.splitlines()
                    print("\nTHE QUIT'S LOG LINES:", flush=True)
                    for ln in tail:
                        if ("realm slept" in ln or "[romance] date" in ln
                                or "exit-settle" in ln
                                or "writers quiet" in ln
                                or "The realm sleeps" in ln
                                or "no date spent" in ln):
                            print("  " + ln[:260], flush=True)
                    check("the exit settled the live scene: '[scene] ... the "
                          "realm slept ... - date settled/deferred' is in the "
                          "log (flushed before os._exit)",
                          any("the realm slept" in ln and "skipped on exit"
                              in ln for ln in tail))
                    # the world copy, opened offline
                    db2, conn2 = ph.open_world(os.path.join(w_scn,
                                                            "world.kuzu"))
                    try:
                        from db import romance_engine as re2
                        arcs2 = [a for a in re2._load_arcs(conn2, state=None)
                                 if a["id"] == (arc_b0.get("id") or "")]
                        a2 = arcs2[0] if arcs2 else None
                        clock = ph.rows(conn2, "MATCH (g:GameState) RETURN "
                                        "g.current_date, g.current_time")
                        print(f"\nARC AFTER THE QUIT (world copy, offline): "
                              f"{json.dumps(a2['detail'], default=str)[:700] if a2 else None}"
                              f"\n  state={a2['state'] if a2 else None}  "
                              f"world clock={clock[0] if clock else None}",
                              flush=True)
                        if a2:
                            d2 = a2["detail"]
                            settled = int(d2.get("dates", 0)) >= 1
                            deferred = int(d2.get("next_date_min", 0)) > int(
                                arc_b0.get("next_date_min") or 0)
                            check("after the quit the arc is no longer on the "
                                  "same date number with the same due minute "
                                  "(settled, or deferred) - the date was not "
                                  "lost", settled or deferred or
                                  a2["state"] != "active", str(d2))
                    finally:
                        ph.close_world(db2, conn2)
    finally:
        if srv_cm is not None and not quit_done:
            try:
                srv_cm.__exit__(None, None, None)
            except Exception as exc:
                print(f"[scenario] scenario backend shutdown: {exc}")
        if holder is not None:
            try:
                holder.__exit__(None, None, None)
            except Exception as exc:
                print(f"[scenario] llama holder shutdown: {exc}")

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print(f"  FAILED: {f}", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
