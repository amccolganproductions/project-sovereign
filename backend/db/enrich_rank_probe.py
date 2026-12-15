"""enrich_rank_probe - priority ordering on the background enrichment gate.

Pure probe (no world, no model): exercises `enqueue_enrichment`, `_enrich_slot`,
`hold_enrich`, `set_enrich_only`, `_ENRICH_LIMIT["n"]`, and
`enrich_queue_snapshot` directly with threads and a stub `_enrich_job`.
"""
import contextlib
import io
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db import idle_engine as ie  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.005)
    return bool(pred())


def main():
    orig_job = ie._enrich_job
    orig_n = ie._ENRICH_LIMIT["n"]
    orig_hold = ie._ENRICH_LIMIT["hold"]
    orig_only = ie._ENRICH_LIMIT["only"]
    orig_inflight = set(ie._ENRICH_INFLIGHT)
    orig_order = dict(ie._ENRICH_ORDER)
    orig_seq = ie._ENRICH_SEQ
    orig_nollm = os.environ.get("SOVEREIGN_NO_LLM")

    state_lock = threading.Lock()
    entered = []
    finished = []
    running_now = [0]
    peak_running = [0]
    body_sleep = [0.0]
    arrived_events = {}
    release_events = {}

    def reset_tracking():
        with state_lock:
            entered.clear()
            finished.clear()
            running_now[0] = 0
            peak_running[0] = 0
            body_sleep[0] = 0.0
            arrived_events.clear()
            release_events.clear()
        with ie._ENRICH_GATE:
            ie._ENRICH_INFLIGHT.clear()
            ie._ENRICH_ORDER.clear()
            ie._ENRICH_LIMIT["n"] = 1
            ie._ENRICH_LIMIT["running"] = 0
            ie._ENRICH_LIMIT["hold"] = False
            ie._ENRICH_LIMIT["only"] = None
            ie._ENRICH_GATE.notify_all()

    def stub_job(conn, cid):
        arr = arrived_events.get(cid)
        if arr is not None:
            arr.set()
        with ie._enrich_slot(cid):
            with state_lock:
                entered.append(cid)
                running_now[0] += 1
                if running_now[0] > peak_running[0]:
                    peak_running[0] = running_now[0]
            rel = release_events.get(cid)
            if rel is not None:
                rel.wait(timeout=5.0)
            slp = body_sleep[0]
            if slp > 0:
                time.sleep(slp)
            with state_lock:
                running_now[0] -= 1
                finished.append(cid)

    def quiet_enqueue(cid, why="probe", rank=None):
        arrived_events.setdefault(cid, threading.Event())
        with contextlib.redirect_stdout(io.StringIO()):
            if rank is None:
                return ie.enqueue_enrichment(None, cid, why=why)
            return ie.enqueue_enrichment(None, cid, why=why, rank=rank)

    try:
        os.environ.pop("SOVEREIGN_NO_LLM", None)
        ie._enrich_job = stub_job

        check("rank constants defined (0, 5, 10)",
              (ie.ENRICH_RANK_NOW, ie.ENRICH_RANK_ARRIVAL, ie.ENRICH_RANK_TOWN) == (0, 5, 10))

        # E1. Slot held by first job; queue A(10), B(0), C(5), D(0); release -> B, D, C, A.
        reset_tracking()
        release_events["holder"] = threading.Event()
        quiet_enqueue("holder", rank=ie.ENRICH_RANK_NOW)
        check("E1 holder took the slot",
              wait_until(lambda: entered == ["holder"] and ie.enrich_running() == 1))
        for cid, r in [("A", 10), ("B", 0), ("C", 5), ("D", 0)]:
            quiet_enqueue(cid, rank=r)
        check("E1 all four queued jobs reached the gate",
              all(arrived_events[c].wait(timeout=2.0) for c in ("A", "B", "C", "D")))
        snap = ie.enrich_queue_snapshot()
        waiting_snap = [(c, r) for c, r, s in snap if s == "waiting"]
        check("E1 snapshot shows waiting jobs in (rank, arrival) order",
              waiting_snap == [("B", 0), ("D", 0), ("C", 5), ("A", 10)], str(snap))
        release_events["holder"].set()
        check("E1 all jobs finished after release",
              wait_until(lambda: len(finished) == 5 and ie.enrich_pending() == 0))
        check("E1 order of entry is B, D, C, A",
              entered[1:] == ["B", "D", "C", "A"], str(entered))

        # E2. Five jobs of equal rank enter in the order they were queued.
        reset_tracking()
        ie.hold_enrich(True)
        e2_cids = [f"E2_{i}" for i in range(5)]
        for c in e2_cids:
            quiet_enqueue(c, rank=ie.ENRICH_RANK_ARRIVAL)
        check("E2 all five equal-rank jobs arrived while held",
              all(arrived_events[c].wait(timeout=2.0) for c in e2_cids))
        ie.hold_enrich(False)
        check("E2 all five finished",
              wait_until(lambda: len(finished) == 5 and ie.enrich_pending() == 0))
        check("E2 five equal-rank jobs entered in arrival order",
              entered == e2_cids, str(entered))

        # E3. Duplicate enqueue of a waiting rank-10 cid with rank 0 promotes it ahead of rank 5.
        reset_tracking()
        release_events["E3_hold"] = threading.Event()
        quiet_enqueue("E3_hold", rank=0)
        check("E3 holder running", wait_until(lambda: entered == ["E3_hold"]))
        quiet_enqueue("E3_town", rank=ie.ENRICH_RANK_TOWN)
        quiet_enqueue("E3_arr", rank=ie.ENRICH_RANK_ARRIVAL)
        check("E3 both waiters reached gate",
              arrived_events["E3_town"].wait(timeout=2.0)
              and arrived_events["E3_arr"].wait(timeout=2.0))
        with contextlib.redirect_stdout(io.StringIO()):
            dup_ret = ie.enqueue_enrichment(None, "E3_town", why="met", rank=ie.ENRICH_RANK_NOW)
            run_ret = ie.enqueue_enrichment(None, "E3_hold", why="running", rank=-5)
        snap_after = dict((c, (r, s)) for c, r, s in ie.enrich_queue_snapshot())
        check("E3 promoting duplicate still returns False", dup_ret is False and run_ret is False)
        check("E3 waiting job rank promoted to 0; running job unaffected",
              snap_after.get("E3_town") == (0, "waiting")
              and snap_after.get("E3_hold") == (0, "running"), str(snap_after))
        release_events["E3_hold"].set()
        check("E3 jobs finished",
              wait_until(lambda: len(finished) == 3 and ie.enrich_pending() == 0))
        check("E3 promoted cid entered ahead of rank 5",
              entered[1:] == ["E3_town", "E3_arr"], str(entered))

        # E4. set_enrich_only({x}) admits only x while lower ranks wait; set_enrich_only(None) releases in order.
        reset_tracking()
        ie.hold_enrich(True)
        ie.set_enrich_only({"E4_x"})
        quiet_enqueue("E4_b", rank=0)
        quiet_enqueue("E4_c", rank=5)
        quiet_enqueue("E4_x", rank=10)
        check("E4 all three arrived",
              all(arrived_events[c].wait(timeout=2.0) for c in ("E4_b", "E4_c", "E4_x")))
        ie.hold_enrich(False)
        check("E4 allowed job E4_x finished while filter set",
              wait_until(lambda: finished == ["E4_x"]))
        time.sleep(0.05)
        check("E4 lower-rank forbidden jobs waited behind only-filter",
              entered == ["E4_x"] and ie.enrich_pending() == 2, str(entered))
        ie.set_enrich_only(None)
        check("E4 remaining jobs finished once filter cleared",
              wait_until(lambda: len(finished) == 3 and ie.enrich_pending() == 0))
        check("E4 remaining jobs entered in rank order after E4_x",
              entered == ["E4_x", "E4_b", "E4_c"], str(entered))

        # E5. hold_enrich(True) admits nobody; hold_enrich(False) releases them in order.
        reset_tracking()
        ie.hold_enrich(True)
        quiet_enqueue("E5_10", rank=10)
        quiet_enqueue("E5_0", rank=0)
        quiet_enqueue("E5_5", rank=5)
        check("E5 all three arrived",
              all(arrived_events[c].wait(timeout=2.0) for c in ("E5_10", "E5_0", "E5_5")))
        time.sleep(0.05)
        check("E5 hold_enrich(True) admits nobody",
              entered == [] and ie.enrich_running() == 0 and ie.enrich_pending() == 3)
        ie.hold_enrich(False)
        check("E5 hold_enrich(False) finished all three",
              wait_until(lambda: len(finished) == 3 and ie.enrich_pending() == 0))
        check("E5 released jobs entered in rank order",
              entered == ["E5_0", "E5_5", "E5_10"], str(entered))

        # E6. _ENRICH_LIMIT["n"] = 2 lets two run at once and still starts them in rank order.
        reset_tracking()
        try:
            ie._ENRICH_LIMIT["n"] = 2
            body_sleep[0] = 0.08
            ie.hold_enrich(True)
            for c, r in [("E6_10", 10), ("E6_0", 0), ("E6_5", 5), ("E6_2", 2)]:
                quiet_enqueue(c, rank=r)
            check("E6 all four arrived",
                  all(arrived_events[c].wait(timeout=2.0) for c in ("E6_10", "E6_0", "E6_5", "E6_2")))
            ie.hold_enrich(False)
            check("E6 all four finished at n=2",
                  wait_until(lambda: len(finished) == 4 and ie.enrich_pending() == 0))
            check("E6 two ran at once (peak == 2)",
                  peak_running[0] == 2, f"peak={peak_running[0]}")
            check("E6 started in rank order under n=2",
                  entered == ["E6_0", "E6_2", "E6_5", "E6_10"], str(entered))
        finally:
            with ie._ENRICH_GATE:
                ie._ENRICH_LIMIT["n"] = 1
                ie._ENRICH_GATE.notify_all()
            body_sleep[0] = 0.0

        # E7. Existing behaviour: enqueue_enrichment(conn, cid) with no rank returns True for fresh, False for duplicate/empty/NO_LLM.
        reset_tracking()
        ie.hold_enrich(True)
        with contextlib.redirect_stdout(io.StringIO()):
            r_empty = ie.enqueue_enrichment(None, "")
            r_none = ie.enqueue_enrichment(None, None)
            r_fresh = ie.enqueue_enrichment(None, "E7_soul")
            r_dup = ie.enqueue_enrichment(None, "E7_soul")
        check("E7 empty/None cid returns False", r_empty is False and r_none is False)
        check("E7 fresh cid with no rank returns True", r_fresh is True)
        check("E7 duplicate cid returns False", r_dup is False)
        ie.hold_enrich(False)
        check("E7 fresh job drained cleanly",
              wait_until(lambda: finished == ["E7_soul"] and ie.enrich_pending() == 0))

        os.environ["SOVEREIGN_NO_LLM"] = "1"
        r_nollm = ie.enqueue_enrichment(None, "E7_nollm")
        os.environ.pop("SOVEREIGN_NO_LLM", None)
        check("E7 SOVEREIGN_NO_LLM=1 returns False and queues nothing",
              r_nollm is False and ie.enrich_pending() == 0)

        # E8. A non-urgent job paused by _parley_enrich_hold() must not
        # head-of-line block an urgent parley warm-up (bypass_parley_defer=True)
        # queued later at the same rank.
        reset_tracking()
        orig_parley_hold = ie._parley_enrich_hold
        parley_held = [True]
        ie._parley_enrich_hold = lambda: parley_held[0]
        try:
            quiet_enqueue("E8_bg", rank=ie.ENRICH_RANK_NOW)
            check("E8 non-urgent job arrived at gate while parley hold active",
                  arrived_events["E8_bg"].wait(timeout=2.0))
            time.sleep(0.05)
            check("E8 non-urgent job stays paused during parley hold",
                  entered == [] and ie.enrich_running() == 0, str(entered))
            arrived_events.setdefault("E8_warm", threading.Event())
            with contextlib.redirect_stdout(io.StringIO()):
                warm_ret = ie.enqueue_enrichment(
                    None, "E8_warm", why="parley opened",
                    rank=ie.ENRICH_RANK_NOW, bypass_parley_defer=True)
            check("E8 urgent warm-up queued", warm_ret is True)
            check("E8 urgent warm-up runs immediately without waiting on paused E8_bg",
                  wait_until(lambda: finished == ["E8_warm"], timeout=2.0),
                  f"entered={entered} finished={finished}")
            time.sleep(0.05)
            check("E8 non-urgent job still paused until parley hold clears",
                  entered == ["E8_warm"] and ie.enrich_pending() == 1, str(entered))
            parley_held[0] = False
            ie.wake_enrich_gate()
            check("E8 non-urgent job drains once parley hold clears",
                  wait_until(lambda: finished == ["E8_warm", "E8_bg"] and ie.enrich_pending() == 0),
                  f"entered={entered} finished={finished}")
        finally:
            ie._parley_enrich_hold = orig_parley_hold
            ie.wake_enrich_gate()

    finally:
        ie._enrich_job = orig_job
        with ie._ENRICH_GATE:
            ie._ENRICH_LIMIT["n"] = orig_n
            ie._ENRICH_LIMIT["running"] = 0
            ie._ENRICH_LIMIT["hold"] = orig_hold
            ie._ENRICH_LIMIT["only"] = orig_only
            ie._ENRICH_INFLIGHT.clear()
            ie._ENRICH_INFLIGHT.update(orig_inflight)
            ie._ENRICH_ORDER.clear()
            ie._ENRICH_ORDER.update(orig_order)
            ie._ENRICH_SEQ = orig_seq
            ie._ENRICH_GATE.notify_all()
        if orig_nollm is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = orig_nollm

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
