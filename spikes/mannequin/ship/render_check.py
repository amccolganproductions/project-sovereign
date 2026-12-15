"""Look at the ship mesh (Blender, grey clay, through studio/render.py::grid).

    python ship/render_check.py [grid] [heads] [flat] [compare]     (default: all)

Writes to out/ship/:
  grid_front.png, grid_34.png   the 18 proportion-grid bodies (women top row, men below)
  heads_a.png, heads_b.png      8 varied people, front / three-quarter / profile, each
                                head scaled to one size (the newborn included)
  flat_*.png                    one heavy body, flat-shaded with the triangles shrunk a
                                little so the edges show as gaps: where the density went
  compare.png                   the operated full-resolution skin beside the ship mesh,
                                on the extremes (heavy, busty, thin, newborn)
Bodies are shaded with the SHIPPED normals (apply.ship_body), except the
flat views and the full-mesh columns of compare.png.
"""
from __future__ import annotations

import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(SPIKE / "studio"))
sys.path.insert(0, str(HERE))

import render  # noqa: E402  (studio/render.py)
import apply as ship  # noqa: E402

OUT = SPIKE / "out" / "ship"
FIT = SPIKE / "out" / "shape2" / "fit.npz"

HEAD_PEOPLE = ["Rohese of Crowsnest", "Reynold Miller", "Thyra of Larkhold", "Susanna of Wraithmoor",
               "Robert Hayward", "Thorstein Shepherd", "Constance Weaver", "Rollo Sawyer"]


def load():
    z = np.load(FIT)
    people = json.loads((SPIKE / "shape2" / "people_raw.json").read_text(encoding="utf-8"))
    names = {p["cid"]: p["name"] for p in people}
    cids = [str(c) for c in z["cids"]]
    return cids, z["V"].astype(np.float64), names


def grid_n(cells, out, **kw):
    """render.grid with per-cell normals: cells are (V, F, yaw, N or None). The
    grid computes normals once per placed cell, in row order; this hands it ours
    (turned by the cell's yaw) instead."""
    queue, plain = [], []
    for row in cells:
        r = []
        for c in row:
            if c is None:
                r.append(None)
                continue
            V, F, y, N = c
            r.append((V, F, y))
            queue.append(None if N is None else render.yaw(N, y))
        plain.append(r)
    orig = render.vertex_normals
    it = iter(queue)

    def vn(V, F):
        n = next(it)
        return orig(V, F) if n is None else n

    render.vertex_normals = vn
    try:
        return render.grid(plain, out, **kw)
    finally:
        render.vertex_normals = orig


def ship_of(Vfull):
    return ship.ship_body(Vfull)


def grid_bodies(cids, VV):
    rows = {"F": [], "M": []}
    labs = {"F": [], "M": []}
    for i, c in enumerate(cids):
        if c.startswith("grid_"):
            sex = c.split("_")[1]
            rows[sex].append(i)
    for yaw, tag in ((0, "front"), (35, "34")):
        cells = []
        for sex in ("F", "M"):
            r = []
            for i in rows[sex]:
                V, N = ship_of(VV[i])
                r.append((V, ship.FACES, yaw, N))
            cells.append(r)
        cols = [cids[i][7:].replace("_", " ") for i in rows["F"]]
        render.PREVIEW.mkdir(parents=True, exist_ok=True)
        grid_n(cells, OUT / f"grid_{tag}.png", res=(3600, 1700), col_labels=cols,
               title=f"ship mesh {ship.N_TRIS} t / {ship.N_VERTS} v -- proportion grid, women (top) and men; "
                     f"columns: frame (thin/average/heavy) x waist/hips; {'front' if yaw == 0 else 'three-quarter'}")


def head_cells(V, N, F, height):
    """Faces of the head and neck, scaled about the crown so every head is one size."""
    # a newborn's head is a quarter of her length, an adult's an eighth
    below = (0.19 + 0.15 * np.clip((1.5 - height) / 1.0, 0, 1)) * height
    Fh = render.crop_head(V, F, below=below)
    s = 0.30 / below
    top = V[:, 1].max()
    c = np.array([V[np.unique(Fh), 0].mean(), top, V[np.unique(Fh), 2].mean()])
    Vs = (V - c) * s + c
    return Vs, Fh


def heads(cids, VV, names):
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    # people in columns, views in rows: render.grid frames by WIDTH, so the
    # image must be landscape
    for part, who in (("a", HEAD_PEOPLE[:4]), ("b", HEAD_PEOPLE[4:])):
        per = []
        cols = []
        for nm in who:
            i = by_name[nm]
            V, N = ship_of(VV[i])
            h = V[:, 1].max() - V[:, 1].min()
            Vs, Fh = head_cells(V, N, ship.FACES, h)
            per.append((Vs, Fh, N))
            cols.append(f"{nm} ({h * 100:.0f} cm)")
        cells = [[(Vs, Fh, y, N) for Vs, Fh, N in per] for y in (0, 35, 90)]
        grid_n(cells, OUT / f"heads_{part}.png", res=(2800, 2600), labels=["front", "three-quarter", "profile"],
               col_labels=cols, row_gap=0.10,
               title="ship mesh heads (shipped normals), each scaled to one size")


def headcmp(cids, VV, names):
    """Three-quarter heads: operated full skin / ship (shipped normals) / ship (own normals)."""
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    cells, cols = [[], [], []], []
    for nm in ("Reynold Miller", "Thyra of Larkhold", "Susanna of Wraithmoor", "Robert Hayward"):
        i = by_name[nm]
        V, N = ship_of(VV[i])
        Vop = ship.operated_skin(VV[i])
        h = V[:, 1].max() - V[:, 1].min()
        a, Fa = head_cells(Vop, None, ship.SKIN_FACES, h)
        b, Fb = head_cells(V, None, ship.FACES, h)
        cells[0].append((a, Fa, 35, None))
        cells[1].append((b, Fb, 35, N))
        cells[2].append((b, Fb, 35, None))
        cols.append(nm)
    grid_n(cells, OUT / "heads_vs_full.png", res=(2800, 2600), col_labels=cols, row_gap=0.10,
           labels=["full skin (operated)", "ship, shipped normals", "ship, own normals"],
           title="three-quarter heads: the operated full-resolution skin against the ship mesh")


def unweld(V, F, shrink=0.9):
    P = V[F]
    c = P.mean(axis=1, keepdims=True)
    P = c + shrink * (P - c)
    return P.reshape(-1, 3), np.arange(len(F) * 3).reshape(-1, 3)


def flat(cids, VV, names):
    pick = cids.index("grid_F_heavy_narrow_wide")
    V, _ = ship_of(VV[pick])
    Vu, Fu = unweld(V, ship.FACES, 0.86)
    cells = [[(Vu, Fu, 0, None), (Vu, Fu, 40, None), (Vu, Fu, 90, None), (Vu, Fu, 180, None)]]
    grid_n(cells, OUT / "flat_body.png", res=(3000, 1800),
           col_labels=["front", "three-quarter", "side", "back"],
           title=f"{ship.N_TRIS} triangles, flat-shaded, each shrunk so the edges show "
                 f"(heavy woman, narrow waist, wide hips)")
    h = V[:, 1].max() - V[:, 1].min()
    Vs, Fh = head_cells(V, None, ship.FACES, h)
    Vu, Fu = unweld(Vs, Fh, 0.86)
    hand = np.isin(ship.REGION[ship.FACES], [ship.REGION_NAMES.index("hand")]).all(axis=1)
    Fhd = ship.FACES[hand & (V[ship.FACES][:, :, 0].mean(axis=1) > 0)]
    Vhu, Fhu = unweld(V, Fhd, 0.86)
    foot = np.isin(ship.REGION[ship.FACES], [ship.REGION_NAMES.index("foot")]).all(axis=1)
    Ffd = ship.FACES[foot & (V[ship.FACES][:, :, 0].mean(axis=1) > 0)]
    Vfu, Ffu = unweld(V, Ffd, 0.86)
    _, N = ship_of(VV[pick])
    cells = [[(Vu, Fu, 0, None), (Vu, Fu, 35, None), (Vu, Fu, 90, None)],
             [(Vhu * 3.0, Fhu, 0, None), (Vhu * 3.0, Fhu, 90, None), (Vhu * 3.0, Fhu, 180, None)],
             [(Vfu * 3.0, Ffu, 0, None), (Vfu * 3.0, Ffu, 60, None), (V * 3.0, Ffd, 60, N)]]
    grid_n(cells, OUT / "flat_head_hand.png", res=(2000, 2000), row_gap=0.08,
           col_labels=["front", "three-quarter / side", "profile / back"],
           title="head, left hand, left foot (x3), flat-shaded triangles; last foot smooth (shipped normals)")


def compare(cids, VV, names):
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    pick = [("grid_F_heavy_narrow_wide", "heavy woman, wide hips"),
            ("grid_M_heavy_thick_narrow", "heavy man, thick waist"),
            (cids[by_name["Hild Chandler"]], "Hild Chandler (ample bust)"),
            ("grid_F_thin_narrow_wide", "thin woman")]
    cells, labels = [], []
    for c, lab in pick:
        i = cids.index(c)
        V, N = ship_of(VV[i])
        Vop = ship.operated_skin(VV[i])
        cells.append([(Vop, ship.SKIN_FACES, 0, None), (V, ship.FACES, 0, N),
                      (Vop, ship.SKIN_FACES, 40, None), (V, ship.FACES, 40, N),
                      (V, ship.FACES, 40, None)])
        labels.append(lab)
    grid_n(cells, OUT / "compare.png", res=(3000, 2900), labels=labels,
           col_labels=["full skin", "ship", "full skin 3/4", "ship 3/4", "ship 3/4 own normals"],
           title="operated full-resolution skin (24.8k t) vs ship mesh")


def torso(cids, VV, names):
    """Close-up of the trunk (bust, belly, hips) on the extremes: full skin vs ship."""
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    pick = [("grid_F_heavy_narrow_wide", "heavy woman"), (cids[by_name["Hild Chandler"]], "Hild (ample)"),
            ("grid_M_heavy_thick_narrow", "heavy man")]

    def band(V, F):
        h = V[:, 1].max()
        y = V[F][:, :, 1]
        x = np.abs(V[F][:, :, 0])
        return F[((y > 0.45 * h) & (y < 0.80 * h) & (x < 0.24 * h)).all(axis=1)]

    cells = []
    for yaw in (0, 40):
        row = []
        for c, _ in pick:
            i = cids.index(c)
            V, N = ship_of(VV[i])
            Vop = ship.operated_skin(VV[i])
            row += [(Vop, band(Vop, ship.SKIN_FACES), yaw, None), (V, band(V, ship.FACES), yaw, N)]
        cells.append(row)
    cols = []
    for _, lab in pick:
        cols += [f"{lab}: full", "ship"]
    grid_n(cells, OUT / "torso.png", res=(3600, 1700), col_labels=cols, labels=["front", "three-quarter"],
           row_gap=0.08, title="trunk close-up: operated full skin beside the ship mesh (shipped normals)")


def extremes(cids, VV, names):
    """The bodies the verifier flags (newborn, the 132 cm woman, the heaviest
    belly): operated full skin / ship / ship flat-shaded, each scaled to 1.6 m."""
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    pick = [(cids[by_name["Rohese of Crowsnest"]], "Rohese (newborn, x3.5)"),
            (cids[by_name["Signy Underhill"]], "Signy (132 cm)"),
            ("grid_F_heavy_thick_narrow", "heavy woman, thick waist")]
    cells, cols = [[], [], []], []
    for c, lab in pick:
        i = cids.index(c)
        V, N = ship_of(VV[i])
        Vop = ship.operated_skin(VV[i])
        s = 1.6 / (V[:, 1].max() - V[:, 1].min())
        Vu, Fu = unweld(V * s, ship.FACES, 1.0)
        for r, cell in enumerate([(Vop * s, ship.SKIN_FACES, 30, None), (V * s, ship.FACES, 30, N),
                                  (Vu, Fu, 30, None)]):
            cells[r].append(cell)
        cols.append(lab)
    grid_n(cells, OUT / "extremes.png", res=(2400, 2400), col_labels=cols,
           labels=["full skin (operated)", "ship, shipped normals", "ship, flat"], row_gap=0.15,
           title="the flagged extremes, each scaled to 1.6 m")


def children(cids, VV, names):
    by_name = {names.get(c, c): i for i, c in enumerate(cids)}
    who = ["Rohese of Crowsnest", "Reynold Miller", "Guthrum Brook", "Wulfrun of Crowsnest", "Ewan Shepherd",
           "Derbforgaill Smith", "Signy Underhill", "Robert Hayward", "Hild Chandler", "Sarra Bridger"]
    cells = [[]]
    for nm in who:
        V, N = ship_of(VV[by_name[nm]])
        cells[0].append((V, ship.FACES, 25, N))
    grid_n(cells, OUT / "people.png", res=(3600, 1300), col_labels=[w.split(" ")[0] for w in who],
           title="ship mesh on real people: newborn, children, short, heavy, busty (three-quarter)")


if __name__ == "__main__":
    cids, VV, names = load()
    what = sys.argv[1:] or ["grid", "heads", "headcmp", "flat", "compare", "torso", "extremes", "people"]
    if "torso" in what:
        torso(cids, VV, names)
    if "headcmp" in what:
        headcmp(cids, VV, names)
    if "extremes" in what:
        extremes(cids, VV, names)
    if "grid" in what:
        grid_bodies(cids, VV)
    if "heads" in what:
        heads(cids, VV, names)
    if "flat" in what:
        flat(cids, VV, names)
    if "compare" in what:
        compare(cids, VV, names)
    if "people" in what:
        children(cids, VV, names)
    print("done")
