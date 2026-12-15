"""Forge one seed and print stage digests (determinism check).
usage: python tools_forge_digest.py SEED [N_COUNTIES] [TWICE]"""
import contextlib
import hashlib
import io
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np  # noqa: E402
from db.map_generator import MapGenerator  # noqa: E402
from db.export_terrain import export_terrain_data  # noqa: E402
from db.poi_generator import POIGenerator  # noqa: E402


def dg(x, ids=None):
    """Digest; random node ids (uuid4 by design) are replaced by list position so only real drift shows."""
    t = json.dumps(x, sort_keys=True, default=str)
    if ids:
        for k, v in ids.items():
            t = t.replace(k, v)
    return hashlib.md5(t.encode()).hexdigest()[:10]


def forge(seed, n):
    out = {}
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(width=1600, height=900, num_counties=n, num_duchies=max(2, n // 10),
                          num_kingdoms=2, seed=seed)
        nodes, edges = mg.generate()
        ids = {x["id"]: f"N{i}" for i, x in enumerate(nodes)}
        out["map_nodes"] = dg(nodes, ids)
        out["map_edges"] = dg(edges, ids)
        if os.environ.get("FORGE_DUMP"):
            t = json.dumps(edges, sort_keys=True, default=str, indent=0)
            for k, v in ids.items():
                t = t.replace(k, v)
            open(os.environ["FORGE_DUMP"] + ".map", "w").write(t)
        hf = export_terrain_data(mg, nodes, out_dir=os.path.join(tempfile.gettempdir(), f"fd_terrain_{seed}_{os.getpid()}"))
        out["hf"] = hashlib.md5(np.asarray(hf).tobytes()).hexdigest()[:10]
        random.seed(seed)
        pn, pe = POIGenerator(nodes, edges, active_counties=set(), heightfield=hf).generate()
    ids.update({x["id"]: f"P{i}" for i, x in enumerate(pn) if x["id"] not in ids})
    out["poi_nodes"] = dg(pn, ids)
    out["poi_edges"] = dg(pe, ids)
    out["n_poi"] = len(pn)
    if os.environ.get("FORGE_DUMP"):
        t = json.dumps([pn, pe], sort_keys=True, default=str, indent=0)
        for k, v in ids.items():
            t = t.replace(k, v)
        open(os.environ["FORGE_DUMP"], "w").write(t)
    return out


seed = int(sys.argv[1])
n = int(sys.argv[2]) if len(sys.argv) > 2 else 70
for i in range(2 if len(sys.argv) > 3 else 1):
    print(json.dumps(forge(seed, n), sort_keys=True))
