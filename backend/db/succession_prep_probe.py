"""
SUCCESSION PREP (db/succession_prep.py) + THE ENRICHMENT GATE (idle_engine), pinned.

  A. THE GATE. Many enrichments queued at once: never more than N bodies run together
     (N = 1 by default, 2 after set_enrich_parallel(2)); every one finishes;
     _ENRICH_INFLIGHT / enrich_pending() drain to 0.
  B. THE HOLD. hold_enrich(True) starts nothing new; releasing it lets the queue run.
  C. THE JOB. Swaps and restores exactly once when use_forge_model says True, never
     restores when it says False; runs at parallel 2 while it waits and puts 1 back;
     ends "done" with pending 0; an EMPTY queue makes no model swap at all.
  D. SKIP ends the wait, still restores, and the queued souls carry on at parallel 1.
  E. A second start while running is a no-op returning the same status.
  F. A failure ends "failed" with the error text and still restores.
  G. The real circle-seeding (_meet) runs on the world copy without raising.

No real LLM: _accost_enrich, use_forge_model and restore_player_model are fakes.
Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe succession_prep_probe
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ["SOVEREIGN_NO_LLM"] = "1"   # no real model while main boots

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import idle_engine as ie  # noqa: E402
from db import succession_prep as sp  # noqa: E402

os.environ.pop("SOVEREIGN_NO_LLM", None)   # enqueue_enrichment queues nothing under NO_LLM

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def wait_for(fn, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.02)
    return fn()


conn = main.conn
ph_lock = threading.Lock()
FAKE = {"now": 0, "peak": 0, "ran": [], "sleep": 0.05}


def fake_accost(c, cid):
    with ph_lock:
        FAKE["now"] += 1
        FAKE["peak"] = max(FAKE["peak"], FAKE["now"])
    time.sleep(FAKE["sleep"])
    with ph_lock:
        FAKE["now"] -= 1
        FAKE["ran"].append(cid)
    return True


def reset_fake(sleep=0.05):
    with ph_lock:
        FAKE.update(now=0, peak=0, ran=[], sleep=sleep)


ie._accost_enrich = fake_accost
CALLS = {"forge": 0, "restore": 0, "forge_result": True, "forge_raise": False}


def fake_forge():
    CALLS["forge"] += 1
    if CALLS["forge_raise"]:
        raise RuntimeError("model would not come up")
    return CALLS["forge_result"]


def fake_restore(force=False):
    CALLS["restore"] += 1
    return True


main.use_forge_model = fake_forge
main.restore_player_model = fake_restore
sp.POLL_S = 0.05


def queue(n, tag):
    cids = [f"prep_{tag}_{i}" for i in range(n)]
    for cid in cids:
        ie._ENRICH_INFLIGHT.discard(cid)
        ie.enqueue_enrichment(conn, cid, why="probe")
    # The job waits for (and gives priority to) the inner circle _meet names.
    sp._RUN["inner"] = set(cids)
    return cids


def reset_calls(result=True, raise_=False):
    CALLS.update(forge=0, restore=0, forge_result=result, forge_raise=raise_)


# A. the gate -------------------------------------------------------------
ie.set_enrich_parallel(1)
reset_fake()
cids = queue(6, "a1")
check("A pending counts the queue", ie.enrich_pending() >= 1)
check("A all six finish at parallel 1",
      wait_for(lambda: ie.enrich_pending() == 0) and len(FAKE["ran"]) == 6, str(FAKE["ran"]))
check("A never more than 1 body at once", FAKE["peak"] == 1, f"peak {FAKE['peak']}")

ie.set_enrich_parallel(2)
reset_fake()
queue(8, "a2")
check("A all eight finish at parallel 2",
      wait_for(lambda: ie.enrich_pending() == 0) and len(FAKE["ran"]) == 8)
check("A parallel 2 uses both slots and never a third", FAKE["peak"] == 2, f"peak {FAKE['peak']}")
ie.set_enrich_parallel(1)
check("A running counter back to 0", ie.enrich_running() == 0)

# B. the hold -------------------------------------------------------------
reset_fake()
ie.hold_enrich(True)
queue(3, "b")
time.sleep(0.4)
check("B held: nothing started, all pending", FAKE["ran"] == [] and ie.enrich_pending() == 3,
      f"ran {FAKE['ran']} pending {ie.enrich_pending()}")
ie.hold_enrich(False)
check("B released: the queue runs", wait_for(lambda: ie.enrich_pending() == 0)
      and len(FAKE["ran"]) == 3)

# C. the job: swaps and restores once ------------------------------------------
real_meet = sp._meet
sp._meet = lambda c: queue(5, "c")
reset_fake(0.15)
reset_calls(True)
st0 = sp.start(conn)
check("C start returns a status", st0["phase"] in ("meeting", "swapping", "writing"), str(st0))
check("C job ends done", wait_for(lambda: sp.status()["phase"] in ("done", "failed"), 60)
      and sp.status()["phase"] == "done", str(sp.status()))
st = sp.status()
check("C swapped once and restored once", CALLS["forge"] == 1 and CALLS["restore"] == 1, str(CALLS))
check("C fast_model reported", st["fast_model"] is True)
check("C total 5, done 5, left 0", (st["total"], st["done"], st["left"]) == (5, 5, 0), str(st))
check("C ran at parallel 2 during prep", FAKE["peak"] == 2, f"peak {FAKE['peak']}")
check("C gate back at parallel 1 and not held",
      ie._ENRICH_LIMIT["n"] == 1 and ie._ENRICH_LIMIT["hold"] is False)

reset_fake()
reset_calls(False)
sp.start(conn)
check("C no-swap run ends done", wait_for(lambda: sp.status()["phase"] == "done", 60)
      and sp.status()["phase"] == "done", str(sp.status()))
check("C use_forge_model False -> never restored",
      CALLS["forge"] == 1 and CALLS["restore"] == 0 and sp.status()["fast_model"] is False, str(CALLS))

# empty queue: no swap, straight to done
sp._meet = lambda c: None
reset_calls(True)
sp.start(conn)
check("C empty queue ends done", wait_for(lambda: sp.status()["phase"] == "done", 30)
      and sp.status()["phase"] == "done")
check("C empty queue makes no model swap", CALLS["forge"] == 0 and CALLS["restore"] == 0, str(CALLS))

# D. skip + E. second start ---------------------------------------------------
sp._meet = lambda c: queue(6, "d")
reset_fake(0.4)
reset_calls(True)
st1 = sp.start(conn)
wait_for(lambda: sp.status()["phase"] == "writing", 20)
st2 = sp.start(conn)
check("E second start while running is a no-op (same phase, one swap)",
      st2["phase"] in ("swapping", "writing") and CALLS["forge"] == 1, str(st2))
check("E still one job thread", sum(t.name == "succession-prep" for t in threading.enumerate()) == 1)
sk = sp.skip()
check("D skip returns a status", "phase" in sk)
check("D skip ends the wait with done", wait_for(lambda: sp.status()["phase"] == "done", 20)
      and sp.status()["phase"] == "done", str(sp.status()))
check("D skip still restored once", CALLS["restore"] == 1, str(CALLS))
check("D queued souls were still pending at skip", sp.status()["left"] > 0, str(sp.status()))
check("D gate at parallel 1 after skip", ie._ENRICH_LIMIT["n"] == 1)
check("D the rest carry on in the background",
      wait_for(lambda: ie.enrich_pending() == 0, 60) and FAKE["peak"] <= 2)

# F. failure -------------------------------------------------------------
sp._meet = lambda c: queue(2, "f")
reset_fake()
reset_calls(True, raise_=True)
sp.start(conn)
check("F a model failure ends failed with the error",
      wait_for(lambda: sp.status()["phase"] in ("done", "failed"), 30)
      and sp.status()["phase"] == "failed" and "would not come up" in (sp.status()["error"] or ""),
      str(sp.status()))
check("F gate restored after failure",
      ie._ENRICH_LIMIT["n"] == 1 and ie._ENRICH_LIMIT["hold"] is False)
wait_for(lambda: ie.enrich_pending() == 0, 30)

# G. the real circle seeding ----------------------------------------------------
sp._meet = real_meet
reset_fake(0.01)
try:
    sp._meet(conn)
    ok = True
except Exception as exc:
    ok = False
    print("meet raised:", exc)
check("G the real _meet runs on the world copy", ok)
wait_for(lambda: ie.enrich_pending() == 0, 60)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
