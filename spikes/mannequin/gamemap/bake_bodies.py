"""Bake the bodies of the exported snapshots into out/game_bake/ (not out/ship_bake/).

    cd spikes/mannequin
    C:\\Users\\afoot\\Documents\\sovereign-envs\\anny\\Scripts\\python.exe gamemap/bake_bodies.py

Exactly the recipe of fitstudio/bake_people.py (the same solver shape2/fit2.py, the same baker
ship/bake_ship.bake_bodies) for other souls: solved from each snapshot's physique sheet by the
adapter's `soul` record, with its own solve cache in out/game_bake/. Nothing in out/ship_bake/ is
touched (it is only read: poses.json is copied from it, and the neutral is CHECKED against its
neutral, since every garment binding was authored on that neutral).

Writes out/game_bake/: bodies_cache.npz, body_<cid>.glb, souls.json, lod_neutral.npz,
rest_pose.json, poses.json (copied).
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(SPIKE / "ship"))
sys.path.insert(0, str(SPIKE / "shape2"))
sys.path.insert(0, str(HERE))

import bake_ship  # noqa: E402  (sets MANNEQUIN_OUT to the ship bake: it is only READ here)
import numpy as np  # noqa: E402
import torch  # noqa: E402

import adapter  # noqa: E402
import bodies  # noqa: E402
import common  # noqa: E402
import fit2  # noqa: E402

OUT = SPIKE / "out" / "game_bake"
SNAP = SPIKE / "out" / "gamemap" / "snapshots.json"


def records():
    snaps = json.loads(SNAP.read_text(encoding="utf-8"))
    recs = []
    for s in snaps:
        soul = adapter.adapt(s)["soul"]
        r = dict(soul)
        r["describe"] = s.get("why", "")
        recs.append(r)
    return recs + [bodies.NEUTRAL]


def solver(recs, resolve=False):
    cache = OUT / "solve_cache.pt"
    _sp = pathlib.Path(fit2.__file__).resolve().parent.parent   # the solve reads mapping.py + common.py too
    src = hashlib.sha1(b"".join((p).read_bytes() for p in (pathlib.Path(fit2.__file__), _sp / "mapping.py", _sp / "common.py"))).hexdigest()
    key = json.dumps(["game_bake", src, [[r["cid"], r["physique"], r.get("pheno_override"), r.get("age"),
                                          r.get("gender"), r.get("physical_traits"), r.get("pregnant")]
                                         for r in recs]], sort_keys=True, default=str)
    ref = common.build_model(common.REF_TOPOLOGY)
    lod = common.build_model(common.LOD_TOPOLOGY)
    if cache.exists() and not resolve:
        c = torch.load(cache, weights_only=False)
        if c["key"] == key:
            fit = fit2.Fit2.__new__(fit2.Fit2)
            fit.__dict__.update(c["state"])
            return ref, lod, fit
    fit = fit2.Fit2(ref, recs)
    torch.save({"key": key, "state": fit.__dict__}, cache)
    return ref, lod, fit


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    recs = records()
    bake_ship.bake_bodies(resolve="--resolve" in sys.argv, records=recs, out_dir=OUT, solver=solver)
    shutil.copy2(bake_ship.BAKE / "poses.json", OUT / "poses.json")
    a = np.load(OUT / "bodies_cache.npz")
    b = np.load(bake_ship.BAKE / "bodies_cache.npz")
    ia = list(a["cids"]).index("neutral")
    ib = list(b["cids"]).index("neutral")
    d = float(np.abs(a["V"][ia] - b["V"][ib]).max())
    print(f"neutral vs out/ship_bake neutral: max |dV| {d * 1000:.4f} mm", flush=True)
    if d > 1e-4:
        raise SystemExit("this bake's neutral is not the ship bake's neutral: bindings would not fit")
    print(f"{len(recs) - 1} bodies in {OUT}", flush=True)


if __name__ == "__main__":
    main()
