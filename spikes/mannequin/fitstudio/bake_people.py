"""The Fit Studio's EXTRA bodies: the 30 sample people of shape2/people_raw.json
and the body-type grid (3 frames x 3 waist/hip settings, women and men, plus
the frail..strong tone strip), baked as ship bodies into out/studio_bake/.

    python fitstudio/bake_people.py            # solve (cached) and bake
    python fitstudio/bake_people.py --resolve  # solve again

Run with the Anny venv from spikes/mannequin/, after the ship bake
(ship/build_ship.py, ship/bake_ship.py). Nothing in out/ship_bake/ is
touched: the same solver (shape2/fit2.py) and the same baker
(bake_ship.bake_bodies) as the eight sample souls, with their own cache.

Writes out/studio_bake/: bodies_cache.npz, body_<cid>.glb, souls.json,
poses.json (copied), people.json (what the studio lists: name, sex, age,
height, weight, BMI, the sheet's words, a one-line description).
The neutral is baked again here and CHECKED against out/ship_bake's: every
garment binding is authored on that neutral, so they must be the same body.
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

import bake_ship  # noqa: E402  (sets MANNEQUIN_OUT to the ship bake)
import numpy as np  # noqa: E402
import torch  # noqa: E402

import bodies  # noqa: E402
import common  # noqa: E402
import fit2  # noqa: E402

OUT = SPIKE / "out" / "studio_bake"


def records():
    people = json.loads((SPIKE / "shape2" / "people_raw.json").read_text(encoding="utf-8"))
    recs = []
    for p in people:
        r = fit2.person_record(p)
        r.update(category="person", roles=p.get("roles") or [], titles=p.get("titles") or [],
                 is_noble=bool(p.get("is_noble")))
        recs.append(r)
    for r in fit2.grid_records():
        r = dict(r)
        r.setdefault("roles", [])
        r.update(category="grid" if r["cid"].startswith("grid_") else "tone", titles=[], is_noble=False,
                 describe="")
        recs.append(r)
    return recs + [bodies.NEUTRAL]


def solver(recs, resolve=False):
    cache = OUT / "solve_cache.pt"
    _sp = pathlib.Path(fit2.__file__).resolve().parent.parent   # the solve reads mapping.py + common.py too
    src = hashlib.sha1(b"".join((p).read_bytes() for p in (pathlib.Path(fit2.__file__), _sp / "mapping.py", _sp / "common.py"))).hexdigest()
    key = json.dumps(["studio", src, [[r["cid"], r["physique"], r.get("pheno_override"), r.get("age"),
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
    # the neutral must be the ship bake's neutral (the bindings' body)
    a = np.load(OUT / "bodies_cache.npz")
    b = np.load(bake_ship.BAKE / "bodies_cache.npz")
    ia = list(a["cids"]).index("neutral")
    ib = list(b["cids"]).index("neutral")
    d = float(np.abs(a["V"][ia] - b["V"][ib]).max())
    print(f"neutral vs out/ship_bake neutral: max |dV| {d * 1000:.4f} mm", flush=True)
    if d > 1e-4:
        raise SystemExit("the studio's neutral is not the ship bake's neutral: bindings would not fit")
    souls = json.loads((OUT / "souls.json").read_text(encoding="utf-8"))
    people = []
    for s in souls:
        if s["cid"] == "neutral":
            continue
        ph = s.get("physique") or {}
        people.append({
            "cid": s["cid"], "name": s["name"], "category": s.get("category", "person"),
            "sex": "f" if str(s.get("gender", "")).lower().startswith("f") else "m",
            "age": s.get("age"), "height_cm": ph.get("height_cm"), "weight_kg": ph.get("weight_kg"),
            "bmi": round(float(s["fit"]["bmi"]), 1), "traits": s.get("physical_traits") or [],
            "pregnant": bool(s.get("pregnant")),
            "words": {k: ph.get(k) for k in ("body_fat", "body_shape", "shoulders", "chest", "arms", "waist",
                                             "hips", "bust")},
            "describe": s.get("describe", ""),
            "complexion": ph.get("complexion"),
        })
    (OUT / "people.json").write_text(json.dumps(people, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(people)} studio bodies in {OUT}", flush=True)


if __name__ == "__main__":
    main()
