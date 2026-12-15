"""LIVE parley-first scenario - the real model, real HTTP, no browser.

THE RULE (user, 10-06): THE PLAYER'S PARLEY TAKES PRIORITY OVER SCHEDULE.

THE BUG (10-05 log): the lord stood in a talk with Morag of Merecombe; the
calendar called the council half an hour before the hour; council_session.summon
gave her an order and a walk; two ticks later she was in the Council Hall and the
chat door pruned her from the talk ("you were no longer where the talk was").

What this does, on a COPY of netherbyholt-192068 (never the live world, never
port 8000):

  1. stages a sitting three game-minutes short of its summons;
  2. opens a parley with a seated councillor, in a room that is not the hall;
  3. talks until the calendar calls the table - A1: she is NOT called away, and
     the log says her summons waits on the lord's talk;
  4. talks two more turns - A2: she is still in the room and still in the talk
     (no "pruned stale member", no "withdraws from the talk");
  5. closes the talk - A3: on the next ticks she sets out for the hall, on her
     own feet, and (given the minutes) arrives;
  6. looks at the idle log for the council's wording (evidence);
  7. EVIDENCE ONLY: asks the lord's page whether she would rather go - whatever
     the model answers is the model's; if it answers with a withdraw + go, the
     machinery is checked (no lead chip, she is out of the circle and walking).

IT IS EVIDENCE, NOT A VERDICT ON THE MODEL'S WORDS. What is asserted is the
machinery. Needs llama-server on :8080 (a MAIN-checkout backend on its own world
copy is booted to hold it up if it is down - a worktree has no backend/ai).

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\parley_first_scenario.py
        [--world netherbyholt-192068] [--work <dir>]
"""
import argparse
import datetime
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", default="netherbyholt-192068")
    ap.add_argument("--work", default="")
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
            else tempfile.mkdtemp(prefix="parley_first_scn_"))
    os.makedirs(work, exist_ok=True)
    print(f"[scenario] code under test: {backend_dir}\n"
          f"[scenario] world (COPY of {src_world}) in {work}", flush=True)
    w_scn = sh.copy_world(src_world, os.path.join(work, "scn"))
    w_llm = None

    # --- phase 0: stage the substrate, offline ---------------------------------
    from db import council_engine as ce
    from db import council_session as cs
    from db import drama_engine as de
    from db import sneak_state
    from db.household_generator import page_of

    db, conn = ph.open_world(os.path.join(w_scn, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        fort = fort if fort else None
        # the lord's fort (post_engine.place_of_char can answer a settlement)
        from db import idle_engine as ie
        row = ph.rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                            "(l:LocationNode) RETURN l.id", {"p": pid})
        if row:
            fort = ie.fort_of_room(conn, row[0][0]) or fort
        check("substrate: the lord's fort is resolvable", bool(fort))
        if not fort:
            return 1
        ce.ensure_council(conn, pid)
        hall = cs.council_room(conn, fort)
        check("substrate: the castle has a council hall", bool(hall))
        if not hall:
            return 1
        HALL, HALL_NAME = hall
        # The council day: the first Mon/Wed/Fri on or after the world's date,
        # the clock put at eight in the morning of it, THEN the sitting minted
        # (it would otherwise be late-seeded against whatever time it is).
        today = de.date_of_abs(de.now_abs(conn))
        day = next(today + datetime.timedelta(days=i) for i in range(0, 8)
                   if cs.is_council_day(today + datetime.timedelta(days=i)))
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = 480", {"d": day})
        ev = cs.mint_sitting(conn, fort, pid, day)
        check("substrate: a sitting is on the calendar", bool(ev))
        # A WORLD THAT HAS BEEN PLAYED carries the history of the sitting it
        # already called (the 10-05 world: `called` is set, orders from that
        # call are still on the ledger). This run is the FIRST call of it.
        import json as _json
        _d = ph.rows(conn, "MATCH (e:EventNode {id: $i}) RETURN e.detail",
                     {"i": ev})[0][0]
        _det = _json.loads(_d or "{}")
        _det.pop("called", None)
        _det.pop("deferred", None)
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.detail = $d",
                     {"i": ev, "d": _json.dumps(_det)})
        conn.execute("MATCH (g:GameState) SET g.orders_state = '', "
                     "g.valet_state = ''")
        er = ph.rows(conn, "MATCH (e:EventNode {id: $i}) RETURN e.abs_minute, "
                           "e.duration_min", {"i": ev})[0]
        opens = int(er[0])
        call_min_of_day = (opens - cs.CALL_LEAD_MIN) % 1440
        # Part A starts three minutes short of the summons; part B (the page)
        # goes FIRST, an hour earlier, so nothing the sitting does to the
        # unseated ten minutes before the hour can be mistaken for the valet.
        a_start = call_min_of_day - 3
        start_min = a_start - 57
        conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                     {"t": int(start_min)})
        seated, _ex = cs.attendees(conn, fort, pid, opens)
        # A councillor to hold the talk with: seated, written, grown.
        seated_named = [m for m in seated if m.get("cid")]
        check("substrate: there is a seated council", len(seated_named) >= 3)
        if len(seated_named) < 3:
            return 1
        M = seated_named[0]["cid"]
        M_NAME = seated_named[0].get("name") or "the councillor"
        # Where the talk is held: a room beside the hall, not the hall.
        ring = sorted(r for r in (sneak_state._adjacent_rooms(conn, HALL) or [])
                      if r != HALL)
        check("substrate: the hall has a neighbouring room", bool(ring))
        if not ring:
            return 1
        R0 = ring[0]
        PAGE = page_of(conn, pid)
        # Warm, unafraid souls answer freely.
        for who in (M, PAGE):
            if not who:
                continue
            for table in ("OPINION_OF", "TRUST_OF"):
                try:
                    conn.execute(
                        f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                        f"(b:Character {{id: $b}}) SET r.score = 70",
                        {"a": who, "b": pid})
                except Exception:
                    pass
        print(f"[scenario] day {day} (council day); sitting opens at minute "
              f"{opens % 1440}; summons due at {call_min_of_day}; the clock "
              f"is set to {start_min} (part A starts at {a_start})", flush=True)
        print(f"[scenario] the councillor: {M_NAME}; the talk is in {R0}; "
              f"the hall is {HALL_NAME} ({HALL})", flush=True)
    finally:
        ph.close_world(db, conn)

    extra_env = {"SOVEREIGN_PROMPT_LOG_DIR": work,
                 "SOVEREIGN_INTRO_DONE": "1"}
    holder = None
    srv_cm = None
    try:
        # --- llama: a main-checkout backend holds it up when it is down -------
        if _llama_up():
            print("[scenario] llama-server already answers on :8080",
                  flush=True)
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

        def where(cid):
            try:
                return server.get(f"/api/dev/where/{cid}")
            except Exception:
                return {}

        def log():
            return server.log_text()

        # --- B (EVIDENCE) FIRST: the lord's page, given every reason to go ---------
        # The model decides her acts; prose changes nothing (AGENTS.md). Up to
        # four lines that invite a soul to take her leave - whatever she answers
        # is hers. IF she answers withdraw/leave + go (the 10-05 shape), the
        # machinery is checked live: no lead chip, out of the circle, walking to
        # the place she named, and NOT stood back at the lord's elbow by the
        # valet shadow for twenty minutes (in 10-05 she was back in fifteen).
        server.get(f"/api/dev/teleport/{R0}")
        try:
            server.post("/api/parley/leave", {}, timeout=240.0)
        except Exception as exc:
            print(f"[scenario] (no restored talk to close: {exc})", flush=True)
        if PAGE:
            invites = [
                "Is that all? You look as though you would rather be anywhere "
                "but here.",
                "Go, then. I will not keep you from wherever you would rather "
                "be.",
                "Is that all? Then you may return to wherever you are wanted.",
                "I have no more need of you just now. Go and see to your duties.",
                "You need not stand there. Go, if you would rather be gone.",
                "Leave me. I would be alone for a while.",
            ]
            solo_seen = False
            for k, line in enumerate(invites, 1):
                try:
                    server.get(f"/api/dev/bring/{PAGE}")
                    server.room()
                    mark2 = len(log())
                    rb = server.post("/api/chat",
                                     {"message": line, "to_npc": PAGE},
                                     timeout=240.0)
                except Exception as exc:
                    print(f"[scenario] B attempt {k} failed: {exc}", flush=True)
                    continue
                tb = (rb.get("turn") or {}) if isinstance(rb, dict) else {}
                tb_log = log()[mark2:]
                acts = re.findall(r'"verb":\s*"(\w+)"', tb_log)
                said_leave = '"leave_room": true' in tb_log
                print(f"\n  LORD: (to the page) {line}"
                      f"\n  {tb.get('winner_name')}: "
                      f"{(tb.get('speech') or '').strip()[:300]}"
                      f"\n[scenario] the page's acts: {acts}; "
                      f"leave_room={said_leave}", flush=True)
                if "a solo departure" in tb_log:
                    solo_seen = True
                    check("B1 (live) a withdraw/leave + go is NOT turned into "
                          "a lead offer for the lord",
                          not tb.get("lead_request"))
                    wp = where(PAGE)
                    print(f"[scenario] the page now stands in "
                          f"{wp.get('room_name')} ({wp.get('room')})",
                          flush=True)
                    check("B1 (live) she has left the lord's room",
                          wp.get("room") != R0, f"room={wp.get('room')}")
                    check("B2 (live) the log records her respite from the "
                          "valet shadow",
                          "is given a respite from the shadow" in tb_log)
                    back = False
                    back_at = None
                    for _i in range(10):
                        tk = server.tick(2)
                        if where(PAGE).get("room") == R0:
                            back = True
                            back_at = (tk or {}).get("time")
                            break
                    check("B2 (live) twenty minutes on, the shadow has NOT "
                          "stood her back in the lord's room", not back,
                          f"back at {back_at}")
                    break
            if not solo_seen:
                print("[scenario] B: the model never answered withdraw/leave + "
                      f"go in {len(invites)} tries - machinery not exercised "
                      "live (the offline probe pins it)", flush=True)
            try:
                server.post("/api/parley/leave", {}, timeout=240.0)
            except Exception:
                pass

        # --- the clock to A's start ------------------------------------------------
        def clock_min():
            tk = server.tick(1)
            hh, mm = str((tk or {}).get("time") or "00:00").split(":")
            return int(hh) * 60 + int(mm)

        now_min = clock_min()
        print(f"[scenario] the clock stands at {now_min}; part A starts at "
              f"{a_start}", flush=True)
        guard = 0
        while now_min < a_start and guard < 90:
            gap = a_start - now_min
            tk = server.tick(max(1, min(5, gap)))
            hh, mm = str((tk or {}).get("time") or "00:00").split(":")
            now_min = int(hh) * 60 + int(mm)
            guard += 1
        check("the clock stands short of the summons (the sitting has not "
              "been called yet)",
              a_start - 2 <= now_min < call_min_of_day,
              f"clock {now_min}, summons {call_min_of_day}")

        # --- stage: the lord in R0, the councillor brought to him ------------
        server.get(f"/api/dev/teleport/{R0}")
        # A played world restores the last talk's company at boot: close it, so
        # the talk under test is the one this scenario opens.
        try:
            server.post("/api/parley/leave", {}, timeout=240.0)
        except Exception as exc:
            print(f"[scenario] (no restored talk to close: {exc})", flush=True)
        # No /api/room between the bring and the first line: a room refresh runs
        # the castle pass, which (nobody holding her yet) sends her back to her
        # rota room before the talk has opened. The chat door admits her at
        # once, and the circle is what holds her from then on.
        server.get(f"/api/dev/bring/{M}")
        w0 = where(M)
        check("staged: the councillor stands with the lord, not in the hall",
              w0.get("room") == R0 and w0.get("room") != HALL,
              f"room={w0.get('room')}")
        mark0 = len(log())

        lines = [
            "Good morrow. Stay a moment, and tell me how the county fares.",
            "And the roads? Is anything amiss on the marches?",
            "Go on. What else weighs upon you?",
            "I would hear more of it. Say what you think I should do.",
            "Speak plainly. I am listening.",
            "And what of the garrison? Be honest with me.",
        ]
        called_seen = False
        turns = 0
        for line in lines:
            body = {"message": line, "to_npc": M}
            try:
                r = server.post("/api/chat", body, timeout=240.0)
            except Exception as exc:
                print(f"[scenario] chat failed: {exc}", flush=True)
                break
            turns += 1
            t = (r.get("turn") or {}) if isinstance(r, dict) else {}
            print(f"\n  LORD: {line}\n  {t.get('winner_name', M_NAME)}: "
                  f"{(t.get('speech') or '').strip()[:300]}", flush=True)
            if "the table is called" in log()[mark0:]:
                called_seen = True
                break
        if not called_seen:
            # Push the lord's own clock the last few minutes - the talk is
            # still open, exactly as it is when a long reply spends the time.
            for _ in range(4):
                server.tick(2)
                if "the table is called" in log()[mark0:]:
                    called_seen = True
                    break
        check("A1 the calendar called the table while the lord was in his talk",
              called_seen)
        txt = log()[mark0:]
        m_call = re.search(r"\[council\] the table is called: [^\n]*", txt)
        print(f"[scenario] {m_call.group(0) if m_call else '(no call line)'}",
              flush=True)
        check(f"A1 the log says {M_NAME}'s summons waits on the lord's talk",
              f"{M_NAME} is in the lord's talk" in txt,
              "no 'is in the lord's talk' line")
        check("A1 the call line counts her as held in the lord's talk",
              bool(m_call) and "in the lord's talk" in m_call.group(0))
        wc = where(M)
        check("A1 she has not been walked out of the room",
              wc.get("room") == R0, f"room={wc.get('room')}")

        # --- two more turns: she is still in the talk -------------------------
        for line in ("Hmm. Go on.", "And then?"):
            try:
                r = server.post("/api/chat", {"message": line, "to_npc": M},
                                timeout=240.0)
            except Exception as exc:
                print(f"[scenario] chat failed: {exc}", flush=True)
                break
            t = (r.get("turn") or {}) if isinstance(r, dict) else {}
            print(f"\n  LORD: {line}\n  {t.get('winner_name', M_NAME)}: "
                  f"{(t.get('speech') or '').strip()[:300]}", flush=True)
        txt = log()[mark0:]
        w2 = where(M)
        check("A2 two turns after the call she is STILL in the room",
              w2.get("room") == R0, f"room={w2.get('room')}")
        check("A2 the chat door did not prune her from the talk",
              f"pruned stale member {M_NAME}" not in txt)
        check("A2 she did not withdraw because 'you were no longer where the "
              "talk was'",
              f"{M} withdraws from the talk" not in txt)
        orders_hint = re.search(rf"{re.escape(M_NAME)} .*? attending", txt)
        print(f"[scenario] (idle wording seen mid-talk: "
              f"{orders_hint.group(0) if orders_hint else 'none'})",
              flush=True)

        # --- close the talk; she sets out --------------------------------------
        mark1 = len(log())
        server.post("/api/parley/leave", {}, timeout=240.0)
        arrived = False
        set_out = False
        for i in range(24):
            server.tick(2)
            wt = where(M)
            if "set out for the sitting" in log()[mark1:]:
                set_out = True
            if wt.get("room") == HALL:
                arrived = True
                break
            if i % 3 == 2:
                try:
                    server.post("/api/idle/pulse", {}, timeout=240.0)
                except Exception:
                    pass
        txt1 = log()[mark1:]
        check("A3 the moment the talk closed she was sent for the sitting",
              set_out or arrived,
              "no 'left the lord's talk and set out' line")
        wt = where(M)
        print(f"[scenario] after the close she is in {wt.get('room_name')} "
              f"({wt.get('room')})", flush=True)
        check("A3 she is on her way (walking) or already at the board",
              arrived or wt.get("room") != R0,
              f"room={wt.get('room')}")
        check("A3 she got to the hall on her own feet",
              arrived, f"room={wt.get('room')}")

        # --- the idle log's wording (evidence) ----------------------------------
        seen = []
        for _ in range(3):
            try:
                server.post("/api/idle/pulse", {}, timeout=240.0)
            except Exception:
                pass
            time.sleep(1.0)
        lg = server.idle_log(0)
        for e in (lg.get("entries") or []):
            d = (e.get("doing") or "")
            if "council" in d.lower() or "lord's word" in d:
                seen.append(d)
        for d in seen[:6]:
            print(f"[idle log] {d}", flush=True)
        check("idle log: nothing credits the council's summons to the lord's "
              "word", not any("keeps to the lord's word" in d
                              and "Council" in d for d in seen))

    finally:
        if srv_cm is not None:
            try:
                srv_cm.__exit__(None, None, None)
            except Exception as exc:
                print(f"[scenario] shutdown: {exc}", flush=True)
        if holder is not None:
            try:
                holder.__exit__(None, None, None)
            except Exception as exc:
                print(f"[scenario] holder shutdown: {exc}", flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
