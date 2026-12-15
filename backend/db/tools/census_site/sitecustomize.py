"""Query census: counts and total seconds per normalised Kuzu query text.

query_census.py puts this directory FIRST on PYTHONPATH of each probe child and
sets SOVEREIGN_QUERY_CENSUS=<dir>. It runs the tree's probe_site/sitecustomize
(the stmt cache) and then wraps the cached execute. Each probe process writes
<dir>/census_<script>_<pid>.json at exit.
"""
import atexit, json, os, re, sys, time

_OUT = os.environ.get("SOVEREIGN_QUERY_CENSUS")
_STACK = os.environ.get("SOVEREIGN_CENSUS_STACK", "")   # also tally callers of queries containing this text


def _chain():
    here = os.path.dirname(os.path.abspath(__file__))
    for d in os.environ.get("PYTHONPATH", "").split(os.pathsep):
        f = os.path.join(d, "sitecustomize.py")
        if d and os.path.abspath(d) != here and os.path.exists(f):
            exec(compile(open(f).read(), f, "exec"), {"__file__": f, "__name__": "sitecustomize_chained"})
            return


def _install():
    import kuzu
    stats = {}
    inner = kuzu.Connection.execute
    lit = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|\b\d+(?:\.\d+)?\b")
    ws = re.compile(r"\s+")

    def execute(self, query, parameters=None):
        t = time.perf_counter()
        try:
            return inner(self, query, parameters)
        finally:
            dt = time.perf_counter() - t
            q = query if isinstance(query, str) else "<prepared>"
            key = lit.sub("?", ws.sub(" ", q)).strip()[:400]
            if _STACK and _STACK in key:
                import traceback
                fr = [f"{os.path.basename(f.filename)}:{f.name}" for f in traceback.extract_stack(limit=9)[:-2]]
                sk = "STACK " + " < ".join(reversed(fr))
                a = stats.setdefault(sk + " || " + key[:60], [0, 0.0])
                a[0] += 1
                a[1] += dt
            s = stats.get(key)
            if s is None:
                stats[key] = [1, dt]
            else:
                s[0] += 1
                s[1] += dt

    kuzu.Connection.execute = execute

    def dump():
        name = os.path.splitext(os.path.basename(sys.argv[0] or "x"))[0]
        os.makedirs(_OUT, exist_ok=True)
        with open(os.path.join(_OUT, f"census_{name}_{os.getpid()}.json"), "w") as f:
            json.dump(stats, f)
    atexit.register(dump)


if _OUT:
    try:
        _chain()
        _install()
    except Exception as ex:
        print(f"[census] not installed: {ex}", file=sys.stderr)
