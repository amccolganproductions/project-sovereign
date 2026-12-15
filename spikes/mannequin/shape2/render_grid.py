"""Grey-clay sheets of the shape-v2 bodies (full mesh), via the studio grid renderer.

    python render_grid.py grid      # the 3x3 proportion grids, women and men
    python render_grid.py people    # the 30 studio people, front + three-quarter
"""
import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "studio"))
import common  # noqa: E402
import render  # noqa: E402

OUT = common.OUT / "shape2"
d = np.load(OUT / "fit.npz", allow_pickle=False)
cids = [str(c) for c in d["cids"]]
V, F = d["V"].astype(np.float64), d["F"]
rows = {r["cid"]: r for r in json.loads((OUT / "report.json").read_text(encoding="utf-8"))["rows"]}
what = sys.argv[1] if len(sys.argv) > 1 else "grid"


def body(cid):
    return V[cids.index(cid)]


if what == "grid":
    for sex in ("F", "M"):
        cells, labels = [], []
        for frame in ("thin", "average", "heavy"):
            row = []
            for waist, hips in (("narrow", "wide"), ("average", "average"), ("thick", "narrow")):
                cid = f"grid_{sex}_{frame}_{waist}_{hips}"
                r = rows[cid]
                row += [(body(cid), F, 0), (body(cid), F, 55)]
            cells.append(row)
            labels.append(f"{frame}  ({rows[f'grid_{sex}_{frame}_average_average']['kg'][0]:.0f} kg)")
        render.grid(cells, OUT / f"grid_{sex}.png", res=(3000, 2700), gap=0.10, labels=labels,
                    col_labels=["narrow waist, wide hips", "", "average waist and hips", "",
                                "thick waist, narrow hips", ""], row_gap=0.28)
        print("wrote", OUT / f"grid_{sex}.png")
    cells, labels = [], []
    for sex in ("F", "M"):
        cells.append([c for tn in ("frail", "ordinary", "wiry", "strong")
                      for c in ((body(f"tone_{sex}_{tn}"), F, 0), (body(f"tone_{sex}_{tn}"), F, 55))])
        labels.append("women" if sex == "F" else "men")
    render.grid(cells, OUT / "tone.png", res=(3600, 2300), gap=0.10, labels=labels, row_gap=0.28,
                col_labels=["frail", "", "ordinary", "", "wiry", "", "strong", ""])
    print("wrote", OUT / "tone.png")
else:
    people = json.loads((HERE / "people_raw.json").read_text(encoding="utf-8"))
    adults = [p for p in people if p["age_years"] >= 16]
    for k in range(0, len(adults), 4):
        chunk = adults[k:k + 4]
        cells = [[c for p in chunk for c in ((body(p["cid"]), F, 0), (body(p["cid"]), F, 55))]]
        out = OUT / f"people_{k // 4}.png"
        render.grid(cells, out, res=(3200, 1000), gap=0.10,
                    col_labels=[x for p in chunk for x in (p["name"][:22], "")])
        print("wrote", out)
