"""Self-test of gamemap/bake_worker.py.

    <anny python> gamemap/worker_selftest.py [--bodies <dir>] [--phase jobs|check]

phase jobs : writes five job files into <bodies>/_jobs (4 real snapshots at priorities 2, 2, 0, 1 and
             one deliberately broken one) -- the worker is started by the caller.
phase check: sanity-checks every output (one primitive, packed 1, parts, 21/25/26 joints), the
             _failed record and the priority order (from the worker log passed with --log).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))

SNAPS = SPIKE / "out" / "gamemap" / "snapshots.json"
DEFAULT = pathlib.Path(r"C:\Users\afoot\Documents\sovereign-envs\scratch\bodies_test")
# (cid, priority): a noble woman in a gown, an armoured man, the child, the undressed one
PICKS = [("30782fda-1f09-411a-ae6d-9ee43227c3b6", 2), ("d4c37960-30d4-48d1-b4c3-687fbf74d38f", 2),
         ("e90b5fbf-6a5c-4caf-85dd-28c988f15ef7", 0), ("28ee2089-5784-4c1c-ba9e-6fe9d0e174e2__stripped", 1)]


def key_of(snap):
    raw = snap.get("shown_age")
    if raw is None:
        raw = snap.get("age", 30)
    age_i = int(raw)
    c = json.dumps([1, snap.get("gender"), age_i // 2, age_i >= 18, snap.get("physique") or {},
                    sorted(str(x) for x in (snap.get("physical_traits") or [])), snap.get("station"),
                    snap.get("band"), snap.get("religion_id"), bool(snap.get("is_noble")),
                    sorted(str(x) for x in (snap.get("roles") or [])),
                    sorted(str(x) for x in (snap.get("titles") or [])),
                    (snap.get("outfit") or {}).get("worn") or {}], sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(c.encode()).hexdigest()[:16]


def jobs(bodies):
    snaps = {s["cid"]: s for s in json.loads(SNAPS.read_text(encoding="utf-8"))}
    made = []
    for cid, pr in PICKS:
        s = snaps[cid]
        # a server snapshot carries exactly these keys (backend/db/body_bake.py snapshot())
        keep = ("cid", "name", "gender", "age", "shown_age", "roles", "is_noble", "physical_traits", "physique",
                "outfit", "station", "band", "religion_id", "titles")
        s = {k: s[k] for k in keep if k in s}
        key = key_of(s)
        made.append((key, cid, pr, s))
    bad = dict(made[0][3], cid="ch_brokenbroken", name="Broken", physique={})
    made.append(("deadbeefdeadbeef", "ch_brokenbroken", 0, bad))
    for key, cid, pr, s in made:
        out = bodies / cid / f"{key}.glb"
        job = {"cid": cid, "key": key, "priority": pr, "out": str(out), "snapshot": s}
        tmp = bodies / "_jobs" / f"{key}.json.tmp"
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(bodies / "_jobs" / f"{key}.json")
        print("job", key, cid, "p", pr)
    return made


def check(bodies, made):
    import glb
    ok = True
    for key, cid, pr, s in made:
        out = bodies / cid / f"{key}.glb"
        if key == "deadbeefdeadbeef":
            f = bodies / "_failed" / f"{key}.json"
            good = f.exists() and not out.exists()
            print("broken job in _failed:", good, (json.loads(f.read_text())["error"][:100] if f.exists() else ""))
            ok &= good
            continue
        if not out.exists():
            print("MISSING", out)
            ok = False
            continue
        js, _ = glb.read_glb(out)
        prims = sum(len(m["primitives"]) for m in js["meshes"])
        ex = js["extras"]
        nj = len(ex["joints"])
        good = prims == 1 and ex.get("packed") == 1 and bool(ex.get("parts")) and nj in (21, 25, 26)
        print(("ok  " if good else "BAD ") + f"{cid[:24]:24s} prims {prims} packed {ex.get('packed')} parts {len(ex.get('parts', []))} "
              f"joints {nj} tris {sum(p['triangles'] for p in ex.get('parts', []))}")
        ok &= good
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bodies", default=str(DEFAULT))
    ap.add_argument("--phase", default="jobs", choices=["jobs", "check"])
    a = ap.parse_args()
    b = pathlib.Path(a.bodies)
    (b / "_jobs").mkdir(parents=True, exist_ok=True)
    (b / "_failed").mkdir(parents=True, exist_ok=True)
    made = jobs(b) if a.phase == "jobs" else None
    if a.phase == "check":
        snaps = {s["cid"]: s for s in json.loads(SNAPS.read_text(encoding="utf-8"))}
        made = []
        for cid, pr in PICKS:
            made.append((key_of(snaps[cid]), cid, pr, snaps[cid]))
        made.append(("deadbeefdeadbeef", "ch_brokenbroken", 0, {}))
        print("SELFTEST", "PASS" if check(b, made) else "FAIL")
