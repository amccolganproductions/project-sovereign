"""World fold: close and reopen the Kuzu Database about every 30 game days.

Why (measured 2026-10-27, tmp/grow): with auto_checkpoint off (Kuzu Law #12) a
long-lived Database accumulates uncheckpointed in-memory versions, so plain
scans of unchanged tables slow 6-10x and RSS climbs ~1.5 GB a month. Closing
and reopening the Database folds them (a 240-day catch-up: 1843 s -> 302 s).
NEVER an in-process CHECKPOINT - close + reopen is the only safe fold.

One mechanism for the Span and ordinary play. `run_day_passes` calls
`note_day(day)`; once 30+ game days have passed since the last fold the fold is
OWED. It is paid at a SAFE POINT, never inside a pass or a transaction:
  * ordinary play: main's request middleware, after the endpoint has finished
    (this request is the only one in flight, so the drain succeeds) AND no
    background job/write marker is open (else it defers, see fold_if_owed);
  * the Span: span_engine.step, between days, which rebinds its own handles.
If the world is busy the fold stays owed and is retried at the next safe point
(throttled). State is in memory only - a fresh boot starts a fresh Database.
"""
import threading
import time

FOLD_DAYS = 30
RETRY_S = 15.0

_lock = threading.Lock()
_state = {"last": None, "latest": None, "owed": False, "tried": 0.0, "slept": None}
SLEEP_PATIENCE_S = 6.0      # how long a sleep's fold waits for background work
SLEEP_WINDOW_S = 60.0       # a sleep this recent makes the request "the sleep request"


def note_sleep():
    """world_clock.jump_to calls this when the player sleeps through to morning:
    the request is on a loading screen, so the fold it pays may WAIT a few
    seconds for background work instead of deferring."""
    with _lock:
        _state["slept"] = time.monotonic()


def note_day(day_ord):
    """Record the game day the passes have reached; mark the fold owed at 30+."""
    try:
        day_ord = int(day_ord)
    except (TypeError, ValueError):
        return
    with _lock:
        last = _state["last"]
        if last is None or day_ord < last:      # first sight, or a save restored earlier
            _state["last"] = day_ord
            _state["owed"] = False
        elif day_ord - last >= FOLD_DAYS:
            _state["owed"] = True
        _state["latest"] = day_ord


def is_owed():
    return _state["owed"]


def fold_if_owed(reason="play", *, force_retry=False):
    """Pay the owed fold if any. True = folded, False = busy/skipped (stays owed),
    None = nothing owed. Call ONLY at a safe point (no pass, no open transaction,
    nothing holding the connection across the call)."""
    with _lock:
        if not _state["owed"]:
            return None
        now = time.monotonic()
        if not force_retry and now - _state["tried"] < RETRY_S:
            return False
    # A FOLD IS NEVER URGENT. A background LLM job (reckoning, enrichment,
    # a soul's memory, the ambient slot) holds the connection through a 10-90 s
    # model call, and reopen gives jobs only a 3 s grace before it closes the
    # Database under them. So while ANY world_manager marker is in flight the
    # fold waits for a quiet moment (stays owed; the next safe point retries).
    try:
        import world_manager
        with _lock:
            slept = _state["slept"]
            _state["slept"] = None
        if slept is not None and time.monotonic() - slept <= SLEEP_WINDOW_S:
            # The sleep request (loading screen): wait up to ~6 s for the
            # markers to finish before deciding - jobs first, then writes.
            end = time.monotonic() + SLEEP_PATIENCE_S
            world_manager._wait_background("job", end)
            world_manager._wait_background("write", end)
        busy = world_manager.background_running()
    except Exception:
        busy = []
    if busy:
        print(f"[world] fold ({reason}) waits for background work: {busy[:3]}")
        with _lock:
            _state["tried"] = time.monotonic()
        return False
    with _lock:
        _state["tried"] = time.monotonic()
    try:
        import worlds_api
        ok = worlds_api.reopen_active_world(f"fold: {reason}")
    except Exception as exc:
        print(f"[world] fold ({reason}) skipped: {exc}")
        return False
    if ok:
        with _lock:
            _state["last"] = _state["latest"]
            _state["owed"] = False
        print(f"[world] fold ({reason}) at game day {_state['last']}")
        return True
    print(f"[world] fold ({reason}) deferred (world busy); owed")
    return False


def reset():
    with _lock:
        _state.update(last=None, latest=None, owed=False, tried=0.0)
