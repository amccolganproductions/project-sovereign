"""RIVERS I golden (PLAN_RIVERS_I, phase I-a): the rule-1 identity of the map forge.

For fixed seeds, MapGenerator.generate() + export_terrain_data are run and digested:
SHA-1 of (nodes, edges) with every uuid id remapped by node ordinal, of the returned
heightfield's float32 bytes, of colormap.png / water_diffuse.png, and of the global
random / np.random states after generate and after export. The golden was captured on
d399dd40 BEFORE any Rivers I change; rivers_probe (phase I-c) compares rule-1 output to it.

    <venv python> backend/db/rivers_golden.py capture   # rewrite rivers_probe_golden.json
    <venv python> backend/db/rivers_golden.py check [rule]   # compare (rule 1 must match)
"""
import contextlib
import hashlib
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(_HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(_HERE))

import numpy as np  # noqa: E402

GOLDEN_PATH = os.path.join(_HERE, "rivers_probe_golden.json")
# (seed, width, height, counties): 3 seeds x 40 and 100 counties at the 1600x900 default
# map (100 counties is the wizard default), plus one 1000x1000.
CASES = [(s, 1600, 900, n) for n in (40, 100) for s in (1066, 4242, 77017)] + [(5150, 1000, 1000, 40)]
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _sha(b):
    return hashlib.sha1(b).hexdigest()


def _rng_state_sha():
    st = np.random.get_state()
    return _sha(repr(random.getstate()).encode()), _sha(st[1].tobytes() + repr(st[2:]).encode())


def _graph_sha(nodes, edges):
    """(nodes, edges) as sorted-key JSON, every uuid replaced by its node's ordinal
    (first appearance for any uuid that is not a node id)."""
    order = {}
    for i, n in enumerate(nodes):
        m = _UUID.search(str(n.get("id", "")))
        if m:
            order.setdefault(m.group(0), f"N{i}")
    text = json.dumps({"nodes": nodes, "edges": edges}, sort_keys=True, default=str)

    def _sub(m):
        return order.setdefault(m.group(0), f"U{len(order)}")
    return _sha(_UUID.sub(_sub, text).encode())


def digest(seed, width, height, n_counties, river_course_rule=None):
    from db.export_terrain import export_terrain_data
    from db.map_generator import MapGenerator
    out = tempfile.mkdtemp(prefix="rivers_golden_")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            kw = {} if river_course_rule is None else {"river_course_rule": river_course_rule}
            mg = MapGenerator(width=width, height=height, num_counties=n_counties,
                              num_duchies=max(2, n_counties // 10), num_kingdoms=2, seed=seed, **kw)
            nodes, edges = mg.generate()
            rs_gen = _rng_state_sha()
            graph = _graph_sha(nodes, edges)
            hf = export_terrain_data(mg, nodes, out_dir=out, **kw)
            rs_exp = _rng_state_sha()
        files = {}
        for f in ("heightmap.bin", "colormap.png", "water_diffuse.png"):
            with open(os.path.join(out, f), "rb") as fh:
                files[f] = _sha(fh.read())
        return {"graph": graph, "heightfield": _sha(np.ascontiguousarray(hf, dtype=np.float32).tobytes()),
                "files": files, "rng_after_generate": list(rs_gen), "rng_after_export": list(rs_exp)}
    finally:
        shutil.rmtree(out, ignore_errors=True)


def _key(c):
    return "%d_%dx%d_%d" % c


def main(argv):
    mode = argv[1] if len(argv) > 1 else "check"
    if mode == "capture":
        data = {_key(c): digest(*c) for c in CASES}
        with open(GOLDEN_PATH, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
        print("wrote", GOLDEN_PATH, len(data), "cases")
        return 0
    rule = int(argv[2]) if len(argv) > 2 else None
    with open(GOLDEN_PATH, encoding="utf-8") as fh:
        gold = json.load(fh)
    bad = 0
    for c in CASES:
        d = digest(*c, river_course_rule=rule)
        diff = [k for k in d if d[k] != gold[_key(c)][k]]
        bad += bool(diff)
        print(_key(c), "IDENTICAL" if not diff else "DIFFERS: " + ", ".join(diff))
    print(f"{len(CASES) - bad} identical, {bad} differ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
