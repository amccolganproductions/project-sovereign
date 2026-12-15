"""Headless HTTP scenario — the intro memory pass readiness contract (no LLM).

The intro memory pass (db/memory_gen.run_intro_memory_pass) writes the
spotlight cast's memories in the background while the player reads the first
two chronicle slides; the client shows a "chronicler is still writing" popup
until GET /api/player/intro/ready reports finished. The one hard law of that
design is that the popup can NEVER deadlock: with the LLM off entirely
(SOVEREIGN_NO_LLM=1), the pass must short-circuit to finished and the
spotlight endpoints must serve without hanging on the bounded wait.

That contract — not prose quality, which no scenario can judge — is what this
asserts:
  1. GET /api/player/intro answers (template or chronicle, either is legal).
  2. GET /api/player/intro/ready reports started AND finished promptly.
  3. GET /api/player/intro/spotlights returns within the request timeout
     (the bounded wait must not eat 90s when the pass is already finished).
  4. /ready is stable on a second read (the once-flag holds).

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\intro_ready_scenario.py \
        [backend_dir] [world_copy_dir] [port]
"""
import os
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def main() -> None:
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        backend_dir = os.path.abspath(sys.argv[1])
    else:
        backend_dir = _BACKEND

    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)

    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR"),
                                "intro_ready_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="intro_ready_scenario_")

    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None

    sh.copy_world(src_db, work_dir)

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True,
                           no_llm=True) as server:
        check("server healthy", server.wait_healthy(timeout_s=180.0))

        # 1. The chronicle itself.
        intro = None
        try:
            intro = server.get("/api/player/intro", timeout=60.0)
        except Exception as e:
            check("intro answers", False, str(e))
        else:
            check("intro answers", isinstance(intro, dict)
                  and isinstance(intro.get("slides"), list))

        # 2. Readiness: with no LLM the pass must short-circuit, fast.
        finished = False
        st = {}
        t0 = time.time()
        while time.time() - t0 < 15.0:
            try:
                st = server.get("/api/player/intro/ready", timeout=10.0)
            except Exception:
                st = {}
            if st.get("finished"):
                finished = True
                break
            time.sleep(0.5)
        check("ready reports started", bool(st.get("started")),
              f"status={st}")
        check("ready short-circuits to finished under no-LLM", finished,
              f"status after 15s={st}")

        # 3. The batch endpoint must not hang on the bounded wait.
        t1 = time.time()
        try:
            bodies = server.get("/api/player/intro/spotlights", timeout=60.0)
            took = time.time() - t1
            check("spotlights batch returns", isinstance(bodies, dict)
                  and "bodies" in bodies)
            check("spotlights batch does not sit out the bounded wait",
                  took < 30.0, f"took {took:.1f}s")
        except Exception as e:
            check("spotlights batch returns", False, str(e))
            check("spotlights batch does not sit out the bounded wait", False)

        # 4. The once-flag holds.
        try:
            st2 = server.get("/api/player/intro/ready", timeout=10.0)
            check("ready is stable on re-read",
                  bool(st2.get("started")) and bool(st2.get("finished")))
        except Exception as e:
            check("ready is stable on re-read", False, str(e))

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print(f"  FAILED: {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
