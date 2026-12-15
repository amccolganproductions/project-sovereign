"""LIVE scene-walk scenario - a courtship date, the real model, real HTTP.

THE BUG (10-05 playtest): a date between Morag of Merecombe and Richard Hayward
spent ~13 turns trying to walk to the courtyard and never moved. The scene's
walk (db/npc_scene.py, "THE WALK") lets two souls in a background scene truly
walk somewhere together. scene_walk_probe pins the MECHANICS offline with the
model scripted; this drives the whole path with the REAL model in the loop, over
HTTP, no browser: a date in a room the lord is NOT in, ~60 pulses.

IT IS EVIDENCE, NOT A VERDICT ON THE MODEL'S CHOICES. Whether the two souls
propose a walk, accept it or let it lapse is theirs. What is asserted is the
machinery: IF a walk was accepted, both souls must arrive TOGETHER in the target
room, the scene must have moved there, and the talk must resume there.

What it prints:
  * every scene line, wordless beat and walk narration as the monitor logged it;
  * every scene turn's ACTS (parsed off the model's raw JSON in the server log);
  * the walk's life: proposed / lapsed / accepted / arrived / failed;
  * where both souls ended.

Needs llama-server on :8080. If it does not answer, a MAIN-checkout backend (on
its own world copy) is booted first to hold llama up - a worktree has no
backend/ai to launch it from - and the scenario backend (this checkout's code,
another world copy) shares it. Never port 8000: if the game is listening there
the scenario does not run.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\scene_walk_scenario.py
        [--pulses 60] [--world <world dir name>] [--work <dir>]
"""
import argparse
import json
import os
import re
import socket
import sys
import tempfile
import time
import urllib.request
from typing import Any, Dict, List, Optional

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


def _listening(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _llama_up() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                    timeout=3.0) as r:
            return r.status == 200
    except Exception:
        return False


def _dialogue_turns(log_text: str) -> List[Dict[str, Any]]:
    """Every raw dialogue-model response in the server log, in order."""
    out = []
    for m in re.finditer(
            r"--- DEBUG: Dialogue Generator Combined Response ---\n(.*?)\n"
            r"\n?------------------------------------------", log_text,
            re.S):
        try:
            out.append(json.loads(m.group(1)))
        except Exception:
            continue
    return out


def _acts_text(turn: Dict[str, Any]) -> str:
    bits = []
    for a in (turn.get("acts") or []):
        if isinstance(a, dict):
            v = a.get("verb")
            t = a.get("target")
            bits.append(f"{v}->{t}" if t else str(v))
    return ", ".join(bits) or "(none)"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pulses", type=int, default=60)
    ap.add_argument("--world", default="netherbyholt-192068")
    ap.add_argument("--work", default="")
    ap.add_argument("--room-name", default="great hall",
                    help="the date is held in the first room of the keep whose "
                         "name contains this (a hall with company in it is "
                         "where a soul wants somewhere quieter); falls back to "
                         "the far end of a room chain")
    args = ap.parse_args()

    # --- the live game's port is never touched -----------------------------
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
            else tempfile.mkdtemp(prefix="scene_walk_scn_"))
    os.makedirs(work, exist_ok=True)
    print(f"[scenario] code under test: {backend_dir}\n"
          f"[scenario] world (COPY of {src_world}) in {work}", flush=True)
    w_scn = sh.copy_world(src_world, os.path.join(work, "scn"))
    w_llm = None

    # --- phase 0: pick the pair and stage the substrate, offline ------------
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
                 if (age_of(r[3]) or 0) >= 20 and (age_of(r[3]) or 0) <= 55]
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

        for m_ in men:
            for w_ in women:
                if fit(m_, w_) and len(pairs) < 6:
                    pairs.append({"a": m_[0], "an": m_[1],
                                  "b": w_[0], "bn": w_[1]})
        if not pairs:       # no man/woman fit: any two adults
            for i, x in enumerate(grown):
                for y in grown[i + 1:]:
                    if fit(x, y) and len(pairs) < 6:
                        pairs.append({"a": x[0], "an": x[1],
                                      "b": y[0], "bn": y[1]})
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
        check("substrate: a pair of enriched adult residents and a room "
              "chain to walk", bool(pairs) and bool(chain),
              f"pairs={len(pairs)} chain={chain}")
        if not pairs or not chain:
            return 1
        # The rapport gate (romance_engine.begin_arc): met, and standing
        # regard. Both staged for every candidate pair, offline.
        for p in pairs:
            for x, y, score in ((p["a"], p["b"], 60), (p["b"], p["a"], 40)):
                have = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:HAS_MET]"
                                     "->(b:Character {id: $b}) RETURN r",
                               {"a": x, "b": y})
                if not have:
                    conn.execute("MATCH (a:Character {id: $a}), "
                                 "(b:Character {id: $b}) "
                                 "CREATE (a)-[:HAS_MET]->(b)",
                                 {"a": x, "b": y})
                op = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:"
                                   "OPINION_OF]->(b:Character {id: $b}) "
                                   "RETURN r.score", {"a": x, "b": y})
                if op:
                    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]"
                                 "->(b:Character {id: $b}) SET r.score = $s",
                                 {"a": x, "b": y, "s": score})
                else:
                    conn.execute("MATCH (a:Character {id: $a}), "
                                 "(b:Character {id: $b}) CREATE (a)-[:"
                                 "OPINION_OF {score: $s}]->(b)",
                                 {"a": x, "b": y, "s": score})
        # Midday: no night door-bars, nobody asleep.
        conn.execute("MATCH (g:GameState) SET g.current_time = 600")
    finally:
        ph.close_world(db, conn)

    R0 = date_room or chain[0]      # the date is held here
    # ...and the lord stands as far off as the chain reaches: NOT in the
    # scene's room.
    R_FAR = chain[-1] if chain[-1] != R0 else chain[0]
    extra_env = {"SOVEREIGN_PROMPT_LOG_DIR": work}
    holder = None
    srv_cm = None
    try:
        # --- llama: a main-checkout backend holds it up when it is down -----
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
        check("the realm answers on a world copy", True)
        server.wait_llama(timeout_s=300.0)
        server.room()       # populate placement

        # --- stage: the lord far off, the pair in R0, the date armed --------
        server.get(f"/api/dev/teleport/{R_FAR}")
        started = None
        for p in pairs:
            server.get(f"/api/dev/place/{p['a']}/{R0}")
            server.get(f"/api/dev/place/{p['b']}/{R0}")
            res = server.post(f"/api/dev/romance/start?a={p['a']}&b={p['b']}",
                              None)
            if res and not res.get("refused"):
                started = p
                break
            print(f"[scenario] arc refused for {p['an']} / {p['bn']} "
                  f"({res}); trying the next pair", flush=True)
        check("a courtship arc was begun", started is not None)
        if not started:
            return 1
        A, B, AN, BN = started["a"], started["b"], started["an"], started["bn"]
        print(f"[scenario] the date: {AN} courts {BN}, in {R0}; the lord "
              f"stands in {R_FAR}", flush=True)

        def where(cid):
            try:
                return server.get(f"/api/dev/where/{cid}")
            except Exception:
                return {}

        def scene():
            try:
                return server.get("/api/dev/scene")
            except Exception:
                return {"live": False}

        def start_date():
            server.get(f"/api/dev/place/{A}/{R0}")
            server.get(f"/api/dev/place/{B}/{R0}")
            server.post(f"/api/dev/romance/start?a={A}&b={B}", None)
            # A throttled pulse silently drops the nudge: ask again until one
            # of them is a real pump.
            for _try in range(8):
                res_ = server.nudge(A, "seek_person", B)
                if not (res_ or {}).get("throttled"):
                    return res_
                time.sleep(5.2)
            return res_

        start_date()

        # --- drive the pulses ------------------------------------------------
        seq = 0
        # The souls of whatever walk the scene last held: the date I staged is
        # not the only scene in the keep (the league starts its own - the
        # incident's pair among them), so the assertions follow the WALK's own
        # cids, never the pair I armed.
        walk_cids: Dict[str, str] = {}
        rows: List[Dict[str, Any]] = []         # every monitor row, in order
        marks: List[Dict[str, Any]] = []        # walk milestones with state
        n = 0
        restarts = 0
        t_end = time.monotonic() + 30 * 60
        while n < args.pulses and time.monotonic() < t_end:
            r = server.post("/api/idle/pulse", {}, timeout=240.0)
            if r.get("throttled"):
                time.sleep(1.0)
                continue
            n += 1
            lg = server.idle_log(seq)
            seq = lg.get("seq", seq)
            fresh = [e for e in (lg.get("entries") or [])
                     if e.get("kind") == "scene"]
            sc = scene()
            if sc.get("live") and sc.get("walk"):
                walk_cids = {"leader": sc["walk"].get("leader"),
                             "follower": sc["walk"].get("follower")}
            for e in fresh:
                rows.append(e)
                ap_ = e.get("applied") or ""
                txt = (e.get("doing") or "").strip()
                print(f"[pulse {n:2}] {e.get('name')}: {ap_} | {txt[:230]}",
                      flush=True)
                if ap_ == "scene:walk":
                    la = where(walk_cids.get("leader") or A)
                    fb = where(walk_cids.get("follower") or B)
                    st = {"pulse": n, "text": txt,
                          "scene_room": sc.get("room"),
                          "a_room": la.get("room"), "b_room": fb.get("room"),
                          "a_name": la.get("room_name"),
                          "b_name": fb.get("room_name"),
                          "leader": la.get("name"), "follower": fb.get("name")}
                    marks.append(st)
                    print(f"[pulse {n:2}]   where: {la.get('name')} in "
                          f"{la.get('room_name')}, {fb.get('name')} in "
                          f"{fb.get('room_name')}; scene room {sc.get('room')}",
                          flush=True)
            if sc.get("live") and (sc.get("walk") or sc.get("proposal")):
                print(f"[pulse {n:2}]   state: "
                      f"proposal={sc.get('proposal')} walk={sc.get('walk')} "
                      f"turns={sc.get('turns')}", flush=True)
            if not sc.get("live"):
                closed = [e for e in fresh
                          if e.get("applied") == "scene:close"]
                if not closed and not any(e.get("applied") == "scene:open"
                                          for e in rows):
                    # never opened yet - the seek is still under way
                    continue
                if restarts < 3 and n < args.pulses:
                    restarts += 1
                    # SETTLE FIRST. A farewell often ends with a soul walking
                    # off on a resolve of her own (the goto lane, not ours); a
                    # date re-armed on top of a half-finished walk closes at
                    # once, 'they parted'. A few quiet pulses let her arrive.
                    for _settle in range(5):
                        pr_ = server.post("/api/idle/pulse", {}, timeout=240.0)
                        if pr_.get("throttled"):
                            time.sleep(5.2)
                    print(f"[scenario] the scene is over; re-arming the date "
                          f"(restart {restarts})", flush=True)
                    start_date()

        # A walk still on the road when the budget ran out is given the pulses
        # to finish (up to 20 more): the machinery is judged on walks that had
        # their chance to arrive.
        extra = 0
        while extra < 20 and (scene().get("walk")):
            r = server.post("/api/idle/pulse", {}, timeout=240.0)
            if r.get("throttled"):
                time.sleep(1.0)
                continue
            extra += 1
            n += 1
            lg = server.idle_log(seq)
            seq = lg.get("seq", seq)
            sc = scene()
            if sc.get("live") and sc.get("walk"):
                walk_cids = {"leader": sc["walk"].get("leader"),
                             "follower": sc["walk"].get("follower")}
            for e in [e for e in (lg.get("entries") or [])
                      if e.get("kind") == "scene"]:
                rows.append(e)
                txt = (e.get("doing") or "").strip()
                print(f"[pulse {n:2}] {e.get('name')}: {e.get('applied')} | "
                      f"{txt[:230]}", flush=True)
                if e.get("applied") == "scene:walk":
                    la = where(walk_cids.get("leader") or A)
                    fb = where(walk_cids.get("follower") or B)
                    marks.append({"pulse": n, "text": txt,
                                  "scene_room": sc.get("room"),
                                  "a_room": la.get("room"),
                                  "b_room": fb.get("room"),
                                  "a_name": la.get("room_name"),
                                  "b_name": fb.get("room_name"),
                                  "leader": la.get("name"),
                                  "follower": fb.get("name")})
        if extra:
            print(f"[scenario] {extra} extra pulse(s) to let the last walk "
                  f"finish", flush=True)

        # --- the evidence ---------------------------------------------------
        sc_end = scene()
        a_end, b_end = where(A), where(B)
        log_text = server.log_text()
        turns = _dialogue_turns(log_text)
        print("\n================ EVIDENCE ================", flush=True)
        print(f"pulses driven: {n}   scene turns generated: {len(turns)}",
              flush=True)
        print("\nEVERY SCENE TURN'S ACTS:", flush=True)
        for i, t in enumerate(turns, 1):
            print(f"  turn {i:2}: acts=[{_acts_text(t)}]  "
                  f"speech={(t.get('speech') or '')[:70]!r}"
                  + ("  (WORDLESS)" if not (t.get("speech") or "").strip()
                     else ""), flush=True)
        prints = [ln for ln in log_text.splitlines()
                  if ln.startswith("[scene]")
                  and any(k in ln for k in (
                      "would have the other walk", "did not go along",
                      "leads", "come into", "could not begin", "failed",
                      "went nowhere", "no way there", "falls into talk",
                      "ends", ": "))]
        print("\nTHE WALK'S LIFE (server log):", flush=True)
        for ln in prints:
            if any(k in ln for k in ("walk", "leads", "come into", "falls into",
                                     "talk with")) or "parted" in ln \
                    or "said their fill" in ln or "took their leave" in ln:
                print("  " + ln[:230], flush=True)

        proposed = sum(1 for ln in prints if "would have the other walk" in ln)
        lapsed = sum(1 for ln in prints if "did not go along" in ln)
        accepted = [ln for ln in prints if " leads " in ln and " toward " in ln]
        arrived = [ln for ln in prints if " come into " in ln]
        failed = [ln for ln in prints
                  if "could not begin" in ln or "went nowhere" in ln
                  or ("walk to" in ln and "failed" in ln)]
        wordless = sum(1 for t in turns if not (t.get("speech") or "").strip())
        walk_rows = [e for e in rows if e.get("applied") == "scene:walk"]
        beat_rows = [e for e in rows if e.get("applied") == "scene:beat"]
        print(f"\nproposals={proposed} lapsed={lapsed} accepted="
              f"{len(accepted)} arrived={len(arrived)} failed={len(failed)} "
              f"wordless turns={wordless} (beats filed={len(beat_rows)})",
              flush=True)
        print("\nNARRATION LINES filed by the walk:", flush=True)
        for e in walk_rows:
            print("  " + (e.get("doing") or ""), flush=True)
        print(f"\nWHERE THE STAGED PAIR ENDED:\n  {AN}: "
              f"{a_end.get('room_name')} ({a_end.get('room')})\n  {BN}: "
              f"{b_end.get('room_name')} ({b_end.get('room')})", flush=True)
        if walk_cids:
            lw = where(walk_cids.get("leader"))
            fw = where(walk_cids.get("follower"))
            print(f"WHERE THE LAST WALKERS ENDED:\n  {lw.get('name')}: "
                  f"{lw.get('room_name')} ({lw.get('room')})\n  "
                  f"{fw.get('name')}: {fw.get('room_name')} "
                  f"({fw.get('room')})", flush=True)
        print(f"  scene live: {sc_end.get('live')}"
              + (f", scene room: {sc_end.get('room')}"
                 if sc_end.get('live') else ""), flush=True)

        # --- the assertions: the machinery, never the model's choices -------
        check("the date opened as a scene (the real model, real pulses)",
              any(e.get("applied") == "scene:open" for e in rows)
              or any("falls into talk" in ln for ln in prints))
        check("the scene produced real dialogue turns", len(turns) >= 2,
              f"turns={len(turns)}")
        if wordless:
            check("a wordless turn showed up in the monitor as a filed beat",
                  len(beat_rows) >= 1,
                  f"wordless={wordless} beats={len(beat_rows)}")
        if not accepted:
            print("\nNO WALK WAS ACCEPTED in this run (proposals="
                  f"{proposed}, lapsed={lapsed}) - the model's choice; the "
                  "machinery assertions below do not apply.", flush=True)
            if proposed == 0 and any(
                    "lead" in _acts_text(t) or "go->" in _acts_text(t)
                    for t in turns):
                check("a `lead`/`go` act in the model's turns became a "
                      "proposal", False,
                      "acts named a place but the scene recorded no proposal")
        else:
            arr_marks = [m for m in marks if "come into" in m["text"]]
            check("an accepted walk ARRIVED (no failure closed it)",
                  len(arrived) >= len(accepted) and not failed,
                  f"accepted={len(accepted)} arrived={len(arrived)} "
                  f"failed={failed}")
            if arr_marks:
                for m0 in arr_marks:
                    check(f"at arrival (pulse {m0['pulse']}) BOTH souls stood "
                          f"in the target room - together, and it is the "
                          f"scene's room now",
                          bool(m0["a_room"]) and m0["a_room"] == m0["b_room"]
                          == m0["scene_room"],
                          f"{m0['leader']}={m0['a_room']} "
                          f"{m0['follower']}={m0['b_room']} "
                          f"scene={m0['scene_room']}")
                # The talk resumed THERE: after EACH arrival row a spoken line
                # (or a filed beat) followed, unless the talk ended on arrival.
                for idx, e0 in enumerate(rows):
                    if "come into" not in (e0.get("doing") or ""):
                        continue
                    nxt = rows[idx + 1:]
                    after = [e for e in nxt if e.get("applied") in
                             ("scene:line", "scene:beat", "scene:walk",
                              "scene:close")]
                    first = after[0].get("applied") if after else None
                    # still waiting on the run's last pulse is not a failure
                    check(f"the talk RESUMED after the arrival at row {idx} "
                          f"(a line, a further walk or an honest close "
                          f"followed)", first is not None or idx == len(rows) - 1,
                          f"rows after: {[e.get('applied') for e in nxt]}")
    finally:
        if srv_cm is not None:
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
