"""Slow-request watchdog — the black box recorder for API freezes.

2026-07-20: a live session froze every kuzu-touching endpoint for ~3 minutes
(/api/room 182.5s, /api/idle/pulse 139.4s) while llama sat idle and the
kuzu-free endpoints stayed at ~1ms. The perf ring proved THAT it happened but
died with the process, and nothing recorded WHERE the time went. This module
closes that hole: any /api request still running after THRESHOLD_S gets every
thread's Python stack dumped to <world>/gen/slow_requests.log (re-dumped each
REDUMP_S while it stays stuck), together with the recent perf ring. Next
freeze, the culprit frame is in the file — no live forensics needed.

Deliberately dependency-free and fail-silent: telemetry must never cost a 500
(the perf_stats doctrine).
"""
import itertools
import os
import sys
import threading
import time
import traceback

THRESHOLD_S = 10.0   # a request this old is officially stuck
REDUMP_S = 30.0      # while it stays stuck, re-dump at this cadence
SCAN_S = 5.0         # watchdog wake cadence

_lock = threading.Lock()
_inflight = {}       # token -> {"path", "t0", "last_dump"}
_ids = itertools.count()
_started = False


def request_began(path):
    """Register an inflight request. Returns a token for request_ended."""
    try:
        if not path.startswith("/api/") or path == "/api/health":
            return None
        token = next(_ids)
        with _lock:
            _inflight[token] = {"path": path, "t0": time.monotonic(),
                                "last_dump": 0.0}
        return token
    except Exception:
        return None


def request_ended(token):
    try:
        if token is None:
            return
        with _lock:
            _inflight.pop(token, None)
    except Exception:
        pass


def _log_path():
    try:
        from db import world_paths
        d = world_paths.gen_dir()
        if d:
            os.makedirs(d, exist_ok=True)
            return os.path.join(d, "slow_requests.log")
    except Exception:
        pass
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "slow_requests.log")


def _dump(stuck):
    """Append one report: the stuck requests + every thread's stack + the
    recent perf ring. `stuck` is a list of (path, elapsed_s)."""
    lines = []
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    lines.append(f"\n{'=' * 72}")
    lines.append(f"[{stamp}] STUCK REQUESTS: "
                 + ", ".join(f"{p} ({e:.1f}s)" for p, e in stuck))
    try:
        names = {t.ident: t.name for t in threading.enumerate()}
        for ident, frame in sys._current_frames().items():
            lines.append(f"\n--- thread {names.get(ident, ident)} ---")
            lines.append("".join(traceback.format_stack(frame)).rstrip())
    except Exception as exc:
        lines.append(f"(stack walk failed: {exc})")
    try:
        import perf_stats
        lines.append("\n--- recent perf ring ---")
        for row in perf_stats.recent(40):
            lines.append(f"  t+{row.get('t')}s {row.get('path')} "
                         f"{row.get('ms')}ms")
    except Exception:
        pass
    text = "\n".join(lines) + "\n"
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    print(f"[watchdog] {len(stuck)} stuck request(s) — stacks dumped to "
          f"{_log_path()}")


def _scan_loop():
    while True:
        time.sleep(SCAN_S)
        try:
            now = time.monotonic()
            stuck = []
            with _lock:
                for rec in _inflight.values():
                    age = now - rec["t0"]
                    if age >= THRESHOLD_S and now - rec["last_dump"] >= REDUMP_S:
                        rec["last_dump"] = now
                        stuck.append((rec["path"], age))
            if stuck:
                _dump(stuck)
        except Exception:
            pass  # the watchdog outlives its own bad days


def start():
    """Idempotent: launch the daemon scanner once."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_scan_loop, name="slow-watchdog",
                     daemon=True).start()
