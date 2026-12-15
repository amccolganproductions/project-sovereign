"""
Structured generation progress, written atomically to <world>/gen/progress.json
by the generation child process and polled by GET /api/worlds/{id}/gen-status.

The file survives server restarts (world switches don't lose a running
generation's progress) and the child owns the terminal states: done() /
fail() are written here, and the worlds API mirrors them into meta.json.

Two lanes write concurrently since the CPU/GPU overlap: the enrichment pass
(GPU/LLM) and the world-geometry thread (map, terrain, towns). The reporter
is therefore thread-safe and the bar is MONOTONIC — percent never regresses,
whichever lane is further ahead owns the number while messages interleave.

Because only one top-level `message` can be "latest" at a time, a poller that
reads only that field starves whichever lane didn't report most recently —
its row visibly freezes mid-interleave. `_stages` (surfaced as `stages` in
the written JSON) is a small {stage_key: latest_label} map, updated on every
report() call and never cleared, so a poller can drive EVERY tracked lane
from its own latest label each tick instead of just the winner of the last
poll. Additive: a reader that only looks at top-level stage/message/pct is
unaffected.
"""
import json
import os
import threading
import time
import uuid


class NullReporter:
    """No-op stand-in so the pipeline can call progress unconditionally."""

    def report(self, stage, pct, message=""):
        pass

    def done(self):
        pass

    def fail(self, error):
        pass


class ProgressReporter(NullReporter):
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lock = threading.Lock()
        self._t0 = time.time()
        # Per-stage latest label, so a poller can drive BOTH concurrent lanes
        # (build_world's map/terrain/titles/pois thread vs the enrich/souls
        # GPU lane — see the module docstring) live instead of only the one
        # that happened to report most recently. Additive: old readers that
        # only look at top-level stage/message are unaffected.
        self._stages = {}
        self._last = {"status": "generating", "stage": "init", "pct": 0,
                      "message": "", "stages": {}}
        self._write()

    def _write(self):
        # Windows: os.replace fails with WinError 5 while ANOTHER process has
        # the destination open — and the server reads progress.json every
        # 1.5s for the wizard's polling. Unique tmp name (concurrent lanes
        # must never share one) + short retries; and a lost progress write
        # must NEVER kill a generation, so after the retries we give up
        # silently rather than raise into the pipeline.
        tmp = f"{self.path}.{uuid.uuid4().hex[:6]}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._last, f)
            for attempt in range(6):
                try:
                    os.replace(tmp, self.path)
                    return
                except PermissionError:
                    time.sleep(0.03 * (attempt + 1))
            os.remove(tmp)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def report(self, stage, pct, message=""):
        with self._lock:
            pct = int(pct)
            if self._last["status"] == "generating":
                pct = max(pct, self._last["pct"])
            if message:
                self._stages[stage] = message
            self._last = {"status": "generating", "stage": stage,
                          "pct": pct, "message": message,
                          "stages": dict(self._stages)}
            self._write()
        print(f"[gen {int(pct):3d}% +{time.time() - self._t0:6.1f}s] {stage}: {message}")

    def done(self):
        with self._lock:
            self._last = {"status": "ready", "stage": "done", "pct": 100,
                          "message": "The world is ready.",
                          "stages": dict(self._stages)}
            self._write()

    def fail(self, error):
        with self._lock:
            self._last = {"status": "failed", "stage": self._last.get("stage", "?"),
                          "pct": self._last.get("pct", 0), "message": "",
                          "error": str(error)[:2000],
                          "stages": dict(self._stages)}
            self._write()
