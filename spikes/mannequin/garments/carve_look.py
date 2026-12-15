"""Look-dev for garments/carve.py: carve a DUMPED hair part again and draw it, in seconds.

A bake run with SOVEREIGN_HAIR_CARVE_DUMP=<dir> writes <dir>/<cid>_<piece>.pkl (the fitted
part before the carve, and what the carve needs of the body). Then, from spikes/mannequin:

    <anny python> -m garments.carve_look <dir>/<file>.pkl <out.png> [strength] [density]

draws the part alone, front / side / back / from above / down on the crown: top row as fitted, bottom row carved, flat-lit
with its wash (PIL, a painter's sort; not the game's shader: for the silhouette and where
the paint lies, not for the final colour).
"""
import pickle
import sys

import numpy as np

from . import carve

CELL = 520
# view: (yaw, pitch) degrees; "above" is roughly the game camera, "top" straight down the crown
VIEWS = {"front": (0.0, 0.0), "side": (90.0, 0.0), "back": (180.0, 0.0), "above": (35.0, 50.0), "top": (180.0, 80.0)}


def draw(img, ox, oy, P, F, wash, view, box):
    from PIL import ImageDraw
    yaw, pitch = VIEWS[view]
    a, t = np.radians(yaw), np.radians(pitch)
    R = np.array([[np.cos(a), 0, -np.sin(a)], [0, 1, 0], [np.sin(a), 0, np.cos(a)]])
    T = np.array([[1, 0, 0], [0, np.cos(t), -np.sin(t)], [0, np.sin(t), np.cos(t)]])
    c = 0.5 * (P.min(0) + P.max(0))
    Q = (P - c) @ R.T @ T.T + c
    tri = Q[F]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    light = np.array([0.25, 0.55, 0.8])
    lam = 0.5 + 0.5 * np.clip(n @ (light / np.linalg.norm(light)), 0, 1)
    w = wash[F].mean(1)
    shade = lam * (0.42 + 0.58 * np.clip((w - 0.22) / 0.58, 0, 1))      # the wood shader's wash, roughly
    col = (np.clip(np.array([0.80, 0.64, 0.40])[None, :] * shade[:, None], 0, 1) * 255).astype(int)
    order = np.argsort(tri[:, :, 2].mean(1))
    order = order[n[order, 2] > 0]
    lo, size = box
    k = (CELL - 20) / size
    d = ImageDraw.Draw(img)
    for i in order:
        pts = [(ox + CELL / 2 + (x - 0.0) * k, oy + 10 + (lo[1] + size - y) * k) for x, y in tri[i][:, :2]]
        d.polygon(pts, fill=tuple(col[i]))
    d.text((ox + 8, oy + 6), view, fill=(255, 255, 255))


def main():
    from PIL import Image
    d = pickle.load(open(sys.argv[1], "rb"))
    s = float(sys.argv[3]) if len(sys.argv) > 3 else carve.DEFAULT_STRENGTH
    dens = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
    g = d["g"]
    out = carve.carve_mesh(g, d["frame"], d["gid"], d["params"], d["seed"], s, dens, d["covers"])
    P0, F0 = np.asarray(g["positions"], float), np.asarray(g["indices"])
    P1 = out["positions"]
    lo = np.minimum(P0.min(0), P1.min(0))
    size = float((np.maximum(P0.max(0), P1.max(0)) - lo).max()) + 0.02
    img = Image.new("RGB", (len(VIEWS) * CELL, 2 * CELL), (150, 154, 162))
    for k, view in enumerate(VIEWS):
        draw(img, k * CELL, 0, P0, F0, np.ones(len(P0)), view, (lo, size))
        draw(img, k * CELL, CELL, P1, np.asarray(out.get("indices", F0)), out["wash"], view, (lo, size))
    img.save(sys.argv[2])
    print(f"{d['gid']} {d['params']} strength {s}: {len(F0)} -> {len(out.get("indices", F0))} triangles -> {sys.argv[2]}")


if __name__ == "__main__":
    main()
