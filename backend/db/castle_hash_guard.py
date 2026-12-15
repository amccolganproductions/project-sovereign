"""THE CASTLE HASH GUARD (PLAN_ESTATES §2; restored from the PLAN_CT2 job's hashes.py): hash every legacy fixture case
(as forged, no crown_rule) and every crown_rule-1 case (forts without junctions + the water variants) - the plan JSON,
the served layout JSON, the scene ground - so a change behind a new marker is proved byte-identical for every castle
without it (251 cases).

A MEASURING TOOL, not a probe: it lives beside castle_ab_plot (whose build_case it runs) and, having no "probe" in its
name, run_probes.py never collects it. It opens no world: the cases are castle_fixtures.json, and the world dir it sets
is its own temporary one, removed when it ends. From any directory:

    NJ=6 <main venv python> backend/db/castle_hash_guard.py out.json [base.json]

With a base, the differing cases are listed and the exit code is 1 when any differ."""
import hashlib
import json
import os
import sys
import tempfile
from multiprocessing import Pool

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_FX = None


def h(o):
    return hashlib.sha1(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _init():
    global _FX
    from db import castle_fixtures as cfx
    _FX = cfx.load()             # (once per worker, never per case)


def one(args):
    import numpy as np
    from db import castle_ab_plot as ab
    f, rule = args
    if rule is not None:
        f = dict(f, setting=dict(f["setting"], crown_rule=rule))
    try:
        c = ab.build_case(_FX, f, True)
        hf = c["hf"]
        return (f"{ab.key_of(f)}|{rule}", h(c["plan"]), h(c["layout"]),
                hashlib.sha1(np.asarray(hf).tobytes()).hexdigest()[:16] if hf is not None else None)
    except Exception as e:  # noqa: BLE001
        return (f"{ab.key_of(f)}|{rule}", "ERR " + repr(e), "", "")


def main():
    with tempfile.TemporaryDirectory(prefix="castle_hash_") as td:
        os.environ["SOVEREIGN_WORLD_DIR"] = td        # (always its own: never a world dir the shell names)
        from db import castle_ab_plot as ab
        from db import castle_fixtures as cfx
        fx = cfx.load()
        jobs = []
        for f in ab.forts(fx):
            jobs.append((f, None))
            if not (f["town_joint"] and f["town_joint"].get("junctions")):
                jobs.append((f, 1))
        with Pool(int(os.environ.get("NJ", "8")), initializer=_init) as pool:
            out = {k: [a, b, c] for k, a, b, c in pool.imap_unordered(one, jobs)}
    with open(sys.argv[1], "w") as fh:
        json.dump(out, fh, sort_keys=True, indent=0)
    print(len(out), "cases;", sum(1 for v in out.values() if v[0].startswith("ERR")), "errors")
    if len(sys.argv) > 2:
        with open(sys.argv[2]) as fh:
            base = json.load(fh)
        diff = sorted(k for k in set(out) | set(base) if out.get(k) != base.get(k))
        print(len(diff), "differ from", sys.argv[2], diff[:12])
        return 1 if diff else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
