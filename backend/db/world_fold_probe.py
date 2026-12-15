"""
world_fold_probe.py - the world fold (db/world_fold.py) through the game's own entry.

Advances 70 game days with tick_engine.post_tick (the /api/tick entry: the same
run_day_passes the pulse and waits reach), paying the owed fold at the safe point
after each call exactly as main's request middleware does. Expects two folds
(about day 30 and day 60), a new Database handle each time, and a world that
reads correctly after each: same clock, same population, passes still running.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe world_fold_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _one(conn, q):
    res = conn.execute(q)
    return res.get_next()[0] if res.has_next() else None


def _quiet(world_manager, secs=300.0):
    """Wait for the quiet moment the fold needs: post_tick leaves a real ambient
    job (the idle engine's) in flight, exactly as in play. 300 s, not 60: under a
    loaded machine (11-10) the job outlived 60 s, the fold rightly deferred, and the
    run ended with one fold of two ('two folds in 70 days' red for no fold fault)."""
    import time
    end = time.monotonic() + secs
    while world_manager.background_running() and time.monotonic() < end:
        time.sleep(0.2)


def _sleep_path_check(world_fold, world_manager):
    """The sleep request waits for a job that ends meanwhile; any other request
    defers at once. Uses the state directly - no reopen needed.

    ORDERING, NOT WALL CLOCK (AFK-1129): this used to time the call against a
    1 s threading.Timer (sleep: 0.5 <= dt < 5; ordinary: dt < 0.5), and the
    windows jittered red under -j 8. Now the job is released only from INSIDE
    the fold's own wait (so a sleep fold that returns True provably waited for
    a job still running when it was called, and folded after the job ended),
    and for the ordinary request the job is held until the fold has returned
    (so it provably decided under the open marker, without waiting)."""
    import threading
    for label, slept in (("sleep request", True), ("ordinary request", False)):
        _quiet(world_manager)
        world_fold._state.update(owed=True, tried=0.0, slept=None)
        started = threading.Event()
        release = threading.Event()
        job_done = threading.Event()
        log = []   # the order things happened in
        import worlds_api
        real = worlds_api.reopen_active_world
        real_wait = world_manager._wait_background

        def _fake_reopen(reason, **k):
            # make the fold itself a no-op success without reopening
            log.append(("reopen", release.is_set(),
                        any("probe-sleep-job" in b for b in world_manager.background_running())))
            return True

        def _wait(kind, end):
            if kind == "job" and not any(e[0] == "wait" for e in log):
                log.append(("wait", release.is_set(), job_done.is_set()))
                release.set()   # the job may end now that the fold is waiting on it
            return real_wait(kind, end)

        worlds_api.reopen_active_world = _fake_reopen
        world_manager._wait_background = _wait
        try:
            def _job():
                with world_manager.background_job("probe-sleep-job"):
                    started.set()
                    release.wait(120)
                job_done.set()
            t = threading.Thread(target=_job)
            t.start()
            started.wait(30)
            if slept:
                world_fold.note_sleep()
            r = world_fold.fold_if_owed("probe-sleep", force_retry=True)
            log.append(("returned", release.is_set(), job_done.is_set()))
            release.set()
            t.join()
        finally:
            worlds_api.reopen_active_world = real
            world_manager._wait_background = real_wait
        kinds = [e[0] for e in log]
        if slept:
            # waited while the job was still held, then folded once with the job's marker gone
            check("the sleep request waits for the job and folds",
                  r is True and kinds == ["wait", "reopen", "returned"]
                  and log[0][1:] == (False, False) and log[1][1:] == (True, False),
                  f"{r} {log}")
        else:
            # never waited, never folded, and returned while the job still held its marker
            check("an ordinary request defers at once under a job",
                  r is False and kinds == ["returned"] and log[0][1:] == (False, False)
                  and world_fold.is_owed(), f"{r} {log}")
    world_fold.reset()


def main_():
    import main as m
    import tick_engine
    import world_manager
    from db import world_fold

    world_fold.reset()
    pop_q = "MATCH (c:Character) RETURN count(c)"
    date_q = "MATCH (g:GameState) RETURN g.current_date"
    folds = []
    pop0 = _one(m.conn, pop_q)
    last_conn = m.conn
    deferral_tested = False
    d0 = _one(m.conn, date_q)
    for day in range(1, 71):
        # THE LORD MAY DIE in seventy days. On 11-26 he died of illness on day 46: the heir's succession
        # screen then holds every tick (tick_engine.post_tick returns at once while heir.pending), the
        # clock stood still for the 24 ticks left, and three checks went red for no fold fault. The probe
        # acknowledges the screen as the client does (POST /api/player/succession/ack -> heir.ack).
        try:
            from db import heir as _heir
            _live_h = world_manager.get_handles()[1]
            if _heir.pending(_live_h):
                _heir.ack(_live_h)
                print(f"[probe] day {day}: the lord died; succession acknowledged", flush=True)
        except Exception as exc:
            print(f"[probe] succession ack skipped: {exc}", flush=True)
        tick_engine.post_tick(tick_engine.TickRequest(minutes=1440, skip_idle=True))
        # the safe point: the endpoint has finished (main's middleware does this)
        if world_fold.is_owed() and not deferral_tested:
            # A FOLD NEVER RUNS UNDER A BACKGROUND JOB: with a marker open it
            # defers (False, still owed, same connection), and pays once the
            # marker closes (the normal call just below).
            deferral_tested = True
            conn_before = world_manager.get_handles()[1]
            with world_manager.background_job("probe-job") as _ok:
                r_busy = world_fold.fold_if_owed("probe", force_retry=True)
                check("a fold owed under an open job marker defers (False)",
                      _ok and r_busy is False, repr(r_busy))
                check("... and stays owed", world_fold.is_owed())
                check("... and the connection was not reopened",
                      world_manager.get_handles()[1] is conn_before)
                check("live_conn reads the current handle",
                      world_manager.live_conn(None) is conn_before)
            with world_manager.writing("probe-write") as _okw:
                r_busy = world_fold.fold_if_owed("probe", force_retry=True)
                check("a fold also defers under an open write marker",
                      _okw and r_busy is False and world_fold.is_owed(), repr(r_busy))
        if world_fold.is_owed():
            _quiet(world_manager)
        r = world_fold.fold_if_owed("probe", force_retry=True)
        if r:
            _, live = world_manager.get_handles()
            d_now = _one(live, date_q)
            pop_now = _one(live, pop_q)
            folds.append(day)
            print(f"  fold {len(folds)} after day {day}: clock {d_now}, population {pop_now}",
                  flush=True)
            check(f"fold {len(folds)} gave every module a new connection",
                  live is not last_conn and m.conn is live and tick_engine._conn is live)
            check(f"fold {len(folds)}: the clock reads as {day} days on",
                  (d_now - d0).days == day, f"{d0} -> {d_now}")
            check(f"fold {len(folds)}: population intact",
                  pop_now == pop0 or abs(pop_now - pop0) <= max(5, pop0 // 20),
                  f"{pop0} -> {pop_now}")
            last_conn = live
    check("the deferral was exercised", deferral_tested)
    _sleep_path_check(world_fold, world_manager)
    check("two folds in 70 days", len(folds) == 2, str(folds))
    check("folds fell near days 30 and 60",
          len(folds) == 2 and 29 <= folds[0] <= 32 and 59 <= folds[1] <= 63, str(folds))
    d_end = _one(m.conn, date_q)
    check("the clock ended 70 days on", (d_end - d0).days == 70, f"{d0} -> {d_end}")
    check("nothing owed at the end", not world_fold.is_owed())

    try:
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
