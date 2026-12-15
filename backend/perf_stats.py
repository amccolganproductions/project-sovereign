"""Session perf telemetry (movement-overhaul W0).

A tiny in-memory ring of per-request timings — enough to see WHICH endpoints
decay over a long session and by how much, without writing a byte to the
world. The middleware in main.py feeds every /api/* request; hot paths add
phase-attributed rows of their own (e.g. "/api/room#phases"). Read it back
via GET /api/dev/perf.
"""
import threading
import time
from collections import deque

_lock = threading.Lock()
_ring = deque(maxlen=512)
_t0 = time.time()


def note(path, ms, **extras):
    """Record one timing row. Never raises — telemetry must not cost a 500."""
    try:
        row = {"path": path, "ms": round(float(ms), 1),
               "t": round(time.time() - _t0, 1)}
        if extras:
            row.update(extras)
        with _lock:
            _ring.append(row)
    except Exception:
        pass


def summary():
    """Per-path n/p50/p95/max over the ring."""
    with _lock:
        rows = list(_ring)
    by = {}
    for r in rows:
        by.setdefault(r["path"], []).append(r["ms"])
    out = {}
    for path, vals in sorted(by.items()):
        s = sorted(vals)
        out[path] = {
            "n": len(s),
            "p50": s[len(s) // 2],
            "p95": s[min(len(s) - 1, int(len(s) * 0.95))],
            "max": s[-1],
        }
    return out


def recent(n=25):
    with _lock:
        return list(_ring)[-int(n):]


def uptime():
    return round(time.time() - _t0, 1)
