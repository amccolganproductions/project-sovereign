"""Dress the exported snapshots, through the adapter, into out/game_bake/.

    cd spikes/mannequin
    C:\\Users\\afoot\\Documents\\sovereign-envs\\anny\\Scripts\\python.exe gamemap/dress_game.py [--only <name-part>]

Run bake_bodies.py first (bodies, poses, solve). This is dress_wardrobe's own dressing
(ship/dress_wardrobe.py: make_items, head, assemble -- imported, not copied), pointed at
out/game_bake/ instead of out/ship_bake/:

  * MANNEQUIN_OUT is set to out/game_bake BEFORE common / garments.base load, so the garment
    bindings (garments/*.npz), the bodies cache, the poses and the head landmarks all resolve there.
    The ship bake's bindings are COPIED in (read-only on the ship bake) so only param combinations
    nobody has authored before are authored here.
  * ship/dress_wardrobe.py hard-asserts `common.OUT == out/ship_bake` at import (its line
    `assert common.OUT == BAKE`) and pins OUTW = out/ship_wardrobe. The first is stepped round by
    setting common.OUT to the ship bake for the duration of that one import; the second is never
    used (assemble() is handed an explicit out_path and bake_dir). Nothing is written to
    out/ship_wardrobe, out/ship_wardrobe_before or out/ship_bake.

Writes out/game_bake/dressed_<cid>.glb and souls.json (the lineup's manifest input), plus
dress_report.json (per soul: spec, mapped_pieces, palette, dropped, added, seconds, failures).
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import time
import traceback

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
GB = SPIKE / "out" / "game_bake"
SHIP = SPIKE / "out" / "ship_bake"
SNAP = SPIKE / "out" / "gamemap" / "snapshots.json"

os.environ["MANNEQUIN_OUT"] = str(GB)
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(SPIKE / "ship"))
sys.path.insert(0, str(HERE))

import common  # noqa: E402

assert common.OUT == GB, common.OUT
from garments import base  # noqa: E402

assert base.OUT == GB and base.GOUT == GB / "garments", base.GOUT

# seed the bindings the ship bake already authored (read-only on the ship bake)
seeded = 0
for f in (SHIP / "garments").glob("*.npz"):
    dst = base.GOUT / f.name
    if not dst.exists():
        shutil.copy2(f, dst)
        seeded += 1

# dress_wardrobe asserts common.OUT == out/ship_bake while it imports; allow that one assert
common.OUT = SHIP
import dress_wardrobe as dw  # noqa: E402

common.OUT = GB

import adapter  # noqa: E402
from garments import REGISTRY  # noqa: E402


def outfit_sentence(r):
    parts = []
    for s in r["spec"]:
        g = s["extras"].get("game_garment", s["gid"])
        parts.append(g if g == s["gid"] else f"{g} (as {s['gid']})")
    return ", ".join(parts)


def main():
    only = sys.argv[sys.argv.index("--only") + 1].lower() if "--only" in sys.argv else None
    snaps = json.loads(SNAP.read_text(encoding="utf-8"))
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    souls = json.loads((GB / "souls.json").read_text(encoding="utf-8"))
    by_cid = {s["cid"]: s for s in souls}
    report = {}
    print(f"seeded {seeded} bindings from the ship bake; {len(snaps)} snapshots", flush=True)
    for snap in snaps:
        cid = snap["cid"]
        if only and only not in snap["name"].lower():
            continue
        r = adapter.adapt(snap)
        s = by_cid[cid]
        s.update({k: v for k, v in r["soul"].items() if k not in ("physique", "age", "gender", "physical_traits")})
        soul = dict(r["soul"])
        spec = [(g["gid"], g["params"], g["extras"]) for g in r["spec"] if g["gid"] in REGISTRY]
        entry = {"name": snap["name"], "mapped_pieces": r["mapped_pieces"], "palette": r["palette"],
                 "dropped": r["dropped"], "added": r["added"], "spec": [[a, b] for a, b, _ in spec]}
        t = time.perf_counter()
        try:
            s2 = dict(r["soul"])
            head_items = dw.head(soul, s2, spec)
            hx = r["head_extras"]
            hg = r["outfit_values"]["head"].get("g")
            fixed = []
            for g, p, e in head_items:
                if hx and g == hg and e.get("slot") == "head":
                    e = dict(e, **hx)
                    e["dye"] = r["outfit_values"]["head"].get("dye", e.get("dye"))
                fixed.append((g, p, e))
            full = spec + fixed
            items = dw.make_items(full, neutral)
            counts = dw.assemble(cid, bodies[cid], neutral, items, GB / f"dressed_{cid}.glb",
                                 {"wardrobe": [g for g, _, _ in full], "game_map": True}, bake_dir=GB)
            s["dressed_glb"] = f"out/game_bake/dressed_{cid}.glb"
            s["parts"] = counts
            s["built"] = [{"garment": g, "params": p, **{k: e[k] for k in ("dye", "hex", "fabric", "trim_hex", "lining_hex") if k in e},
                           **({"stand_in_for": e["stand_in_for"]} if "stand_in_for" in e else {})} for g, p, e in full]
            s["not_built_yet"] = [d["game"] for d in r["dropped"] if d["reason"].startswith("not drawn")]
            s["outfit_sentence"] = outfit_sentence(r)
            s["head_plan"] = s2.get("head_plan")
            entry.update(seconds=round(time.perf_counter() - t, 1), triangles=counts["total_triangles"],
                         primitives=counts["primitives"])
            print(f"{snap['name'][:34]:34s} {counts['total_triangles']:6d} t  {counts['primitives']:2d} prims  "
                  f"({time.perf_counter() - t:.0f}s)", flush=True)
        except Exception as ex:                      # one soul failing must not stop the lineup
            entry["error"] = f"{type(ex).__name__}: {ex}"
            entry["trace"] = traceback.format_exc()
            print(f"FAILED {snap['name']}: {entry['error']}", flush=True)
        report[cid] = entry
    (GB / "souls.json").write_text(json.dumps(souls, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (GB / "dress_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    bad = [v["name"] for v in report.values() if "error" in v]
    print(f"dressed {len(report) - len(bad)} of {len(report)}; failed: {bad}", flush=True)


if __name__ == "__main__":
    main()
