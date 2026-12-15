"""LIVE smoke for the 10-04 parley fixes — REAL LLM, on a copy of a world.

The playtest of 2026-10-03 (e-a-t-7ede62): a soul sent away with the lord's
"leave us" bid in the same turn, won the floor and was a member again while
the server had him in another room; every later line read `target=absent`
and the others told the lord there was no one there. This drives the same
shape over HTTP against the true model:

  1. open a talk with soul A and draw soul B (a servant, if one is present)
     into it;
  2. dismiss B with the @servants sentinel (or B by id when B is not a
     servant) and check B is out of the roster, is never re-admitted on the
     following turns, and no turn logs `target=absent`;
  3. keep talking: each NPC turn has speech or a beat, never the parser
     fallback "Looks away.", and the prompt ring shows THE LAST EXCHANGES
     with the speaker's own private thought paired to its own line.

Hard checks are mechanical (roster, log lines, prompt text); the words are
printed for a human to read.

Usage:
    python backend\\db\\parley_door_live_smoke.py <source_world_dir> [port]
"""
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, BACKEND)

import scenario_harness as sh  # noqa: E402

SRC = os.path.abspath(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else None

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def roster_ids(resp):
    r = resp.get("roster") or []
    return {m.get("cid") or m.get("id") for m in r if isinstance(m, dict)}


def say(srv, msg, to=None, tokens=None, timeout=240):
    body = {"message": msg}
    if to:
        body["to_npc"] = to
    if tokens:
        body["tokens"] = tokens
    t0 = time.time()
    resp = srv.post("/api/chat", body, timeout=timeout)
    dt = time.time() - t0
    turn = resp.get("turn") or {}
    spk = turn.get("winner_name") or "?"
    print(f"\n> LORD: {msg}   ({dt:.1f}s)")
    if resp.get("lull") or not turn:
        print(f"  (no turn) narration={resp.get('narration')!r}")
    print(f"  {spk}: beat={turn.get('beat') or turn.get('action')!r}")
    print(f"  {spk}: speech={turn.get('speech')!r}")
    return resp


def turn_words(resp):
    turn = resp.get("turn") or {}
    return (turn.get("speech") or "") + " " + (turn.get("beat") or turn.get("action") or "")


work = tempfile.mkdtemp(prefix="parley_door_smoke_")
prompt_dir = os.path.join(work, "prompts")
os.makedirs(prompt_dir, exist_ok=True)
try:
    world = sh.copy_world(SRC, os.path.join(work, "world"))
    with sh.ScenarioServer(BACKEND, world, port=PORT, no_llm=False,
                           extra_env={"SOVEREIGN_PROMPT_LOG_DIR": prompt_dir}) as srv:
        assert srv.wait_healthy(240), "backend never came up"
        assert srv.wait_llama(600), "llama never loaded"
        room = srv.room()
        npcs = [n for n in (room.get("npcs") or []) if n.get("id")]
        print(f"room {room.get('player_room')}: "
              + ", ".join(f"{n.get('name')} [{','.join(n.get('roles') or [])}]" for n in npcs))
        if len(npcs) < 2:
            print("SKIP: fewer than two souls in the lord's room")
            sys.exit(0)

        def is_servant(n):
            roles = " ".join(n.get("roles") or []).lower()
            return any(w in roles for w in ("servant", "maid", "page", "groom",
                                             "cook", "scullion", "valet", "attendant"))
        servants = [n for n in npcs if is_servant(n)]
        b = servants[0] if servants else npcs[1]
        a = next(n for n in npcs if n["id"] != b["id"])
        print(f"A = {a.get('name')}   B = {b.get('name')} (servant={bool(servants)})")

        r1 = say(srv, "Good morrow. Sit with me a while.", to=a["id"])
        check("the talk opens with A", a["id"] in roster_ids(r1) or bool(r1.get("speech") or r1.get("beat")),
              json.dumps(r1)[:300])
        r2 = say(srv, f"And you, {b.get('name', '').split()[0]} — come, join us.", to=b["id"])
        in_talk = b["id"] in roster_ids(r2)
        print(f"B in the talk after the draw-in: {in_talk}")

        # Dismiss B: the @servants sentinel reaches a member; a non-servant
        # member is dismissed by id only from outside the talk, so use the
        # sentinel whenever B is a servant.
        target = "@servants" if servants else b["id"]
        log_mark = len(srv.log_text())
        r3 = say(srv, "Leave us.", tokens=[{"verb": "command", "do": "leave",
                                             "target_cid": target}])
        check("B is off the roster once dismissed", b["id"] not in roster_ids(r3),
              f"roster={sorted(roster_ids(r3))}")
        for i, line in enumerate(["Now, where were we?",
                                  "Tell me what the household says of me.",
                                  "Hm. And what do you make of it yourself?"]):
            ri = say(srv, line)
            check(f"turn {i + 1}: B never re-admitted", b["id"] not in roster_ids(ri),
                  f"roster={sorted(roster_ids(ri))}")
            words = turn_words(ri)
            check(f"turn {i + 1}: a real turn (or an honest lull), never the parser fallback",
                  bool(words.strip() or ri.get("lull")) and "Looks away." not in words,
                  repr(words)[:200])
        tail = srv.log_text()[log_mark:]
        check("no line after the dismissal reads target=absent", "target=absent" not in tail,
              "\n".join(l for l in tail.splitlines() if "target=absent" in l)[:400])
        check("B never 'won the floor and joins the talk' after dismissal",
              not re.search(re.escape(b["id"]) + r".*joins the talk|"
                            + re.escape(b.get("name", "@@")) + r" won the floor and joins", tail))

        # THE LAST EXCHANGES with a private thought beside the soul's own line.
        prompts = sorted(glob.glob(os.path.join(prompt_dir, "prompt_ring", "prompt_*.txt")),
                         key=os.path.getmtime)
        latest = open(prompts[-1], encoding="utf-8").read() if prompts else ""
        ex = latest[latest.find("THE LAST EXCHANGES"):][:2500] if "THE LAST EXCHANGES" in latest else ""
        check("the last prompt carries THE LAST EXCHANGES", bool(ex), latest[-600:])
        check("…with the speaker's own thought paired to its own line",
              "[Your private thought]:" in ex and "(you" in ex, ex[:800])
        print("\n--- THE LAST EXCHANGES (latest prompt) ---\n" + ex[:1800])
finally:
    shutil.rmtree(work, ignore_errors=True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
