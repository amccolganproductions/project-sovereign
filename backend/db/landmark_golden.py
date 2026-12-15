"""THE V1 GOLDEN (POI interiors P1, 2026-11-01): a digest of what the twelve built landmark planners produced BEFORE P1.

A landmark minted before P1 has `plan_key` rooms and no `landmark_plan` stamp; it is served the v1 plan (rooms and
exterior) forever (landmark_plans._V1_PLANNERS). That promise is only worth what proves it, so this module holds the
proof: for every built kind x a few keys x a few water bearings, the SHA-256 of the canonical JSON of
`plan_landmark(...)` together with `exterior_of(plan)`, written to `landmark_v1_golden.json` AT THE COMMIT BEFORE THE
P1 CHANGE (2e5cadbd's planners). `landmark_v2_probe` recomputes the digests through `plan_landmark(..., version=1)`
and must match every one.

    backend\\.venv\\Scripts\\python.exe backend\\db\\landmark_golden.py        (rewrites the golden: NEVER do this after P1)
"""
import hashlib
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

GOLDEN_PATH = os.path.join(_HERE, "landmark_v1_golden.json")
BUILT_12 = ("Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack", "Ferry Crossing",
            "Charcoal Burner's Kiln", "Lighthouse", "Mine Shaft", "Ranger's Outpost", "Swamp Witch's Hut",
            "Smuggler's Cove", "Bandit Hideout")
KEYS = [f"loc_golden_key_{i}" for i in range(4)]
BEARINGS = (None, 0.0, 90.0, 270.0)


def _canon(o):
    """A JSON-able, order-stable, float-rounded copy (tuples become lists)."""
    if isinstance(o, dict):
        return {str(k): _canon(v) for k, v in sorted(o.items(), key=lambda kv: str(kv[0]))}
    if isinstance(o, (list, tuple)):
        return [_canon(v) for v in o]
    if isinstance(o, float):
        return round(o, 6)
    return o


def digest_of(plan, ext):
    blob = json.dumps({"plan": _canon(plan), "exterior": _canon(ext)}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compute(plan_fn, ext_fn):
    """{"kind|key|bearing": sha256} through plan_fn(kind, key, bearing) -> plan and ext_fn(plan) -> exterior."""
    out = {}
    for kind in BUILT_12:
        for key in KEYS:
            for bearing in BEARINGS:
                plan = plan_fn(kind, key, bearing)
                out[f"{kind}|{key}|{bearing}"] = digest_of(plan, ext_fn(plan))
    return out


if __name__ == "__main__":
    from db import landmark_plans as lp
    gold = compute(lambda k, key, b: lp.plan_landmark(k, key, None, b), lp.exterior_of)
    with open(GOLDEN_PATH, "w", encoding="utf-8") as f:
        json.dump(gold, f, indent=0, sort_keys=True)
    print(f"{len(gold)} digests -> {GOLDEN_PATH}")
