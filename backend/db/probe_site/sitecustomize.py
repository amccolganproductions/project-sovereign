"""Start-up hook for every probe child: the game's Kuzu, not a leakier one.

run_probes.py puts THIS directory on PYTHONPATH for every child it launches,
and Python imports `sitecustomize` by itself at start-up, before the probe's
first line runs.

THE LEAK THE PROBES STILL HAD (2026-10-14). kuzu 0.11.3 leaks ~230 KB per
parameterised execute; `backend/kuzu_stmt_cache.py` fixes it by reusing
prepared statements (bbe47e5). But only main.py and the forge install it, and
war_probe, probe_finances, lifecycle_probe and every other probe that never
does `import main` ran with the leak: each war_probe shard grew to 7-8 GB, the
five shards start together (they are the longest jobs, run first), and that
is what kept running the suite out of memory. The game installs the cache at
boot, so a probe without it was also testing a different engine.

The module is loaded from its file under its real name, so a later
`import kuzu_stmt_cache` (main.py's) finds the same module and its install()
stays a no-op: one wrapper, never two. sys.path is not touched.
"""
import importlib.util
import os
import sys


def _install():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "kuzu_stmt_cache.py")
    if "kuzu_stmt_cache" in sys.modules or not os.path.exists(path):
        return
    try:
        spec = importlib.util.spec_from_file_location("kuzu_stmt_cache", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["kuzu_stmt_cache"] = mod
        spec.loader.exec_module(mod)
        mod.install()
    except Exception as ex:   # no kuzu in this interpreter, or a broken import
        sys.modules.pop("kuzu_stmt_cache", None)
        print(f"[probe_site] kuzu_stmt_cache not installed: {ex}", file=sys.stderr)


_install()
