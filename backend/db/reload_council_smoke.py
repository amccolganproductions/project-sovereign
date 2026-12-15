"""Do the council fixes apply to a world you LOAD, or only to a fresh one?

The question was asked directly — "if I load and start the council again, will
these fixes still work?" — and the honest answer needed checking rather than
asserting, because one of them very nearly did not:

  * seating and the hall-clearing are recomputed at convene, so they apply the
    moment you sit down;
  * but the ACQUAINTANCE pass ("a chancellor" -> his name) started life inside
    the day seeder, and drama_engine.ensure_seeded returns early on a day that
    already has its beats — which is exactly the state a loaded save is in.

So this boots a backend against a world copy WITHOUT advancing a day, and asks
whether the lord knows his own council and whether the table seats souls who
can speak.

Usage: reload_council_smoke.py <backend_dir> <world_copy_dir> <port>
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3])
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=180):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env["SOVEREIGN_NO_LLM"] = "1"     # seating and names are graph work, not model
log = open(os.path.join(WORLD, "reload.log"), "w",
           encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [sh.find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)

try:
    for _ in range(180):
        try:
            http("/api/health", timeout=5)
            break
        except Exception:
            time.sleep(1)
    check("the loaded world answers", True)

    # ONE MINUTE. Not a day — the whole point is that the calendar has NOT
    # rolled over, so nothing the day seeder does can be credited here.
    http("/api/tick", {"minutes": 1, "skip_idle": True})
    http("/api/room")
    http("/api/tick", {"minutes": 1, "skip_idle": True})

    conv = http("/api/council/convene", {"force": True})
    check("the council convenes in a loaded world", bool(conv.get("convened")),
          json.dumps(conv)[:300])
    seated = conv.get("seated") or []
    print(f"[reload] seated {len(seated)}:", flush=True)
    for s in seated:
        print(f"          {s.get('name')} ({s.get('seat')})", flush=True)
    for e in (conv.get("excused") or []):
        print(f"          excused: {e.get('name')} — {e.get('why')}", flush=True)

    # NAMES, NOT OFFICES. A masked soul reads as "a chancellor"; a known one
    # carries a real name. The council is the lord's own — he should know all
    # of them without waiting for tomorrow.
    masked = [s for s in seated
              if str(s.get("name", "")).strip().lower().startswith("a ")
              or str(s.get("name", "")).strip().lower().startswith("the ")]
    check("the lord knows his own council BY NAME on a loaded world "
          "(the acquaintance pass cannot live in the day seeder)",
          not masked,
          ", ".join(str(m.get("name")) for m in masked))

    # And nobody at the board is a soul the chat pipeline cannot cast.
    #
    # /api/room is the LORD's room, and convening moves nobody: he stays in his
    # solar while the council sits (main.py council_convene, commit e47ce14),
    # so reading it here asked "can the solar see the council?" and found the
    # council missing. 2026-10-05: stand him in the hall (the dev teleport goes
    # through the move engine) and read the hall.
    _hall = (conv.get("room") or {}).get("id")
    tp = http(f"/api/dev/teleport/{_hall}") if _hall else {}
    check("the lord takes his place in the hall", bool(tp.get("ok")),
          json.dumps(tp)[:200])
    room = http("/api/room")
    here = {n.get("id"): n for n in (room.get("npcs") or [])}
    ghosts = [s for s in seated if s.get("cid") not in here]
    check("every seated councillor is a soul the room can actually see",
          not ghosts, ", ".join(str(g.get("name")) for g in ghosts))
finally:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
