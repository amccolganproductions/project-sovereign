"""Compare out/game_bake/dressed_*.glb with a before-folder (default out/game_bake_before):
bit-equal positions and indices, part by part. Souls that wear a given set of catalogue ids are
reported separately.

    <anny python> gamemap/compare_dressed.py [before_dir]
"""
import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
import glb  # noqa: E402

NEW = set("work_apron linen_apron poneva lunar_mantlet baldric bycocket straw_hat mitre priests_cap kam_hat kippah "
          "feather_hat turban soroka bascinet kettle_hat great_helm eating_knife ballock_dagger rondel_dagger "
          "baselard seax chatelaine_keys paternoster pilgrim_badge pomander holy_medallion thor_hammer "
          "slavic_lunnitsa lunar_talisman pendant hammer_pendant".split())
before = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else SPIKE / "out" / "game_bake_before"
after = SPIKE / "out" / "game_bake"
snaps = json.loads((SPIKE / "out" / "gamemap" / "snapshots.json").read_text(encoding="utf-8"))
bad = 0
for s in snaps:
    wears = sorted({w["g"] for w in s["outfit"]["worn"].values()} & NEW)
    f = f"dressed_{s['cid']}.glb"
    _, pa, _ = glb.load_parts(before / f)
    _, pb, _ = glb.load_parts(after / f)
    same = len(pa) == len(pb) and all(
        np.array_equal(a["positions"], b["positions"]) and np.array_equal(a["indices"], b["indices"])
        for a, b in zip(pa, pb))
    tag = "IDENTICAL" if same else "differs"
    if not wears and not same:
        bad += 1
    print(f"{s['name'][:36]:36s} {tag:9s} new pieces worn: {wears or '-'}")
print("UNTOUCHED SOULS THAT CHANGED:", bad)
