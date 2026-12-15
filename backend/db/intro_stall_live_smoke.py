"""LIVE smoke: the intro's dossier + spotlight lanes, timed.

THE INCIDENT (wraithmoorwold, 2026-08-01)
-----------------------------------------
Opening the intro, the kin slides showed a portrait, then crawled the text in,
then sat ~30s before the card filled. slow_requests.log caught four
/api/character/<cid>/dossier stalls — 10.2s, 10.9s, 12.9s and 40.3s — all four
threads parked on `from db.population_engine import LOVER_MIN_AGE`, a function-
local import that drags scipy in behind it, with the rest blocked on Python's
per-module import lock.

WHAT THIS RUNS
--------------
The real backend on a world COPY, no model (the model was never the problem):
  * the FIRST dossier of a fresh process — the one that used to pay the import,
  * four MORE dossiers fired concurrently — the ones that used to pile up on
    the import lock behind it,
  * /api/player/intro/spotlights, which must answer without stalling.

Run it on a world COPY — it boots a real uvicorn against whatever you point it at.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\intro_stall_live_smoke.py \\
        <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8131
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import find_venv_python

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail else ""), flush=True)


def http(path, timeout=120):
    t = time.perf_counter()
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        body = json.loads(r.read().decode())
    return body, time.perf_counter() - t


env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_NO_LLM"] = "1"   # the model was never the problem; skip the load
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

try:
    # Wait for the gates, but do NOT touch a dossier yet — the whole point is
    # that the first one lands on a cold process.
    for _ in range(180):
        try:
            http("/api/health", timeout=5)
            break
        except Exception:
            time.sleep(1)
    else:
        raise SystemExit("backend never came up")
    time.sleep(2)

    intro, t_intro = http("/api/player/intro")
    slides = intro.get("slides", [])
    kin = [s for s in slides if s.get("char_id") and not s.get("self")]
    print(f"[smoke] intro: {len(slides)} slides, {len(kin)} spotlight souls "
          f"({t_intro:.2f}s)", flush=True)
    check("the intro serves its spotlight slides", len(kin) >= 3,
          f"{len(kin)} char slides")

    # 1. THE FIRST DOSSIER of a fresh process — the one that paid the import.
    d, t_first = http(f"/api/character/{kin[0]['char_id']}/dossier")
    print(f"[smoke] FIRST dossier of the process: {t_first:.2f}s", flush=True)
    check("the first dossier of a fresh process is not an import stall",
          t_first < 3.0, f"{t_first:.2f}s (was 5.85s warm / 40.3s cold)")
    check("...and it is a real dossier", bool(d.get("name")),
          f"name={d.get('name')!r}")

    # 2. CONCURRENT dossiers — these used to queue on the import lock.
    others = [s["char_id"] for s in kin[1:5]] or [kin[0]["char_id"]]
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(others)) as ex:
        got = list(ex.map(lambda c: http(f"/api/character/{c}/dossier"), others))
    t_conc = time.perf_counter() - t0
    worst = max(t for _, t in got)
    print(f"[smoke] {len(others)} concurrent dossiers: wall {t_conc:.2f}s, "
          f"worst {worst:.2f}s", flush=True)
    check("concurrent dossiers do not pile up behind an import lock",
          worst < 3.0, f"worst {worst:.2f}s")
    check("...and every one of them answered",
          all(b.get("name") for b, _ in got))

    # 3. The spotlight batch must answer without a stall.
    sp, t_sp = http("/api/player/intro/spotlights")
    print(f"[smoke] spotlights batch: {t_sp:.2f}s, "
          f"{len(sp.get('bodies', {}))} keys", flush=True)
    check("the spotlight batch answers", isinstance(sp.get("bodies"), dict))
    check("the spotlight batch does not stall the watchdog (>10s)", t_sp < 10.0,
          f"{t_sp:.2f}s")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
