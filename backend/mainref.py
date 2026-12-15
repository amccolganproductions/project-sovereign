"""The one way to reach the live main module.

Under `uvicorn main:app` (serve.py) the module is `sys.modules["main"]`;
under `python main.py` it is `__main__`. A bare `import main` in the latter
case RE-EXECUTES main.py — which opens a second Kuzu handle and dies on the
single-writer lock (the tick_engine lesson). Engines therefore never import
main at module scope; they ask for whichever instance is actually running.

Returns None when no main is loaded (standalone probes without a stub);
callers that can run headless keep their None-checks.

WHY THE `__main__` FALLBACK IS CHECKED, NOT TRUSTED
---------------------------------------------------
It used to be a bare `sys.modules.get("main") or sys.modules.get("__main__")`,
which quietly assumed `__main__` is always main.py. It is not. The world-gen
child is launched as `python db/population_engine.py` (worlds_api.py), so in
that process `__main__` IS population_engine — and live_main() handed it back
as though it were the server. Every caller then failed on the first attribute
it reached for.

That was not theoretical. `population_engine`'s gen-time page enrichment did
`live_main().generate_placeholder_character_on_demand(...)`, got population_
engine itself, and died on AttributeError into a swallowing except — so every
gen.log on disk carries

    * gen-time page enrichment skipped: module '__main__' has no attribute
      'generate_placeholder_character_on_demand'

and the success line it claims to print, "The lord's own attendant is enriched
at the forge", has never appeared in any world ever made. The absent print was
the tell.

So the fallback now proves the module is main.py before returning it, and a
process that has no live main gets the honest answer: None.
"""
import os
import sys
import threading

# MAIN-READY — the second AttributeError of this class (2026-09-27).
#
# live_main() can hand back a main that EXISTS but is only half-built: under
# uvicorn `sys.modules["main"]` is registered before main.py's body runs, and
# that body does real work at module scope — it seeds HAS_MET, which queues
# enrichment threads (idle_engine.enqueue_enrichment). Those threads reached
# for `generate_placeholder_character_on_demand` thousands of lines before
# main.py had defined it, and every one died on
#
#     [accost] enrichment skipped: module 'main' has no attribute
#     'generate_placeholder_character_on_demand'
#
# fourteen times in the 2026-09-26 log, at boot and again at save-restore.
# main.py sets this event on its LAST line (`mark_main_ready()`); background
# work that may be born during the load waits on it (`wait_main_ready`).
_MAIN_READY = threading.Event()


def mark_main_ready():
    """Called once, by main.py, when its module body has finished."""
    _MAIN_READY.set()


def main_ready():
    """Has the live main finished loading?

    True once main.py has marked itself ready — and True for a probe's STUB
    main (anything live_main() returns that is not main.py itself), which is
    complete the moment it is installed and never marks anything. False while
    main.py is still executing its body, and False when there is no main.
    """
    if _MAIN_READY.is_set():
        return True
    m = live_main()
    if m is None:
        return False
    path = getattr(m, "__file__", None)
    return not (path and os.path.basename(path) == "main.py")


def wait_main_ready(timeout=None):
    """Block until main has finished loading (see main_ready). Returns False
    on timeout, or at once when this process has no main at all — waiting
    would be for something that is never coming."""
    if main_ready():
        return True
    if live_main() is None:
        return False
    return _MAIN_READY.wait(timeout)


def live_main():
    m = sys.modules.get("main")
    if m is not None:
        return m
    # `__main__` is only OUR main when it can prove it. Any other entry point
    # — the gen child above all — gets None rather than a plausible stranger.
    cand = sys.modules.get("__main__")
    if cand is not None and _stands_in_for_main(cand):
        return cand
    return None


def _stands_in_for_main(mod):
    """Two things may answer to `__main__`, and nothing else may.

    1. main.py itself, run as `python main.py`.
    2. A probe that has DELIBERATELY dressed itself as main. Eight of them do
       (deed_probe, order_probe, talk_scene_probe, religion_probe, and friends):
       they define session_history, witnessed_history and the rest at module
       scope so an engine's reach for main lands on the probe's stubs instead
       of booting a real server. That arrangement is deliberate and load-bearing,
       so it survives — but it is now OPT-IN via SOVEREIGN_MAIN_STUB rather than
       inferred from "is anything at all called __main__", which is what let the
       gen child pass for the server.
    """
    path = getattr(mod, "__file__", None)
    if path and os.path.basename(path) == "main.py":
        return True
    return bool(getattr(mod, "SOVEREIGN_MAIN_STUB", False))
