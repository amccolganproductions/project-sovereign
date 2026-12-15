"""Lane T diagnostic: the shoulder's front-view outline, body vs a garment.

    python ship/tailor_profile.py <glb> [garment-name-substring]

Prints, for the figure's left shoulder in the REST pose, (1) the top outline:
the highest point at each |x| (2 cm columns from the neck out), and (2) the
side outline: the furthest |x| at each height from the shoulder point down
20 cm -- the body's and the garment's, and their difference (the cloth's
standoff). A shoulder POINT shows as the top outline running nearly level and
then the side outline dropping straight; a pad shows as standoff growing over
the deltoid.
"""
from __future__ import annotations

import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402

import glb  # noqa: E402


def outline(P, xs, ys, side=1.0, zc=None, half=0.05):
    P = P[(np.sign(P[:, 0]) == side)]
    if zc is not None:
        P = P[np.abs(P[:, 2] - zc) < half]
    top = []
    for x in xs:
        m = np.abs(np.abs(P[:, 0]) - x) < 0.006
        top.append(P[m, 1].max() if m.any() else np.nan)
    sid = []
    for y in ys:
        m = np.abs(P[:, 1] - y) < 0.006
        sid.append(np.abs(P[m, 0]).max() if m.any() else np.nan)
    return np.array(top), np.array(sid)


def main():
    path = pathlib.Path(sys.argv[1])
    sub = sys.argv[2] if len(sys.argv) > 2 else None
    js, parts, skin = glb.load_parts(path)
    W = glb.pose_worlds(skin)
    names = skin["names"]
    sh = W[names.index("upperarm.L")][:3, 3]
    nk = W[names.index("neck")][:3, 3]
    body = parts[0]
    B = body["positions"]
    g = [p for p in parts[1:] if (sub is None or sub in p["name"])]
    G = np.vstack([p["positions"][np.unique(p["indices"])] for p in g if len(p["indices"])])
    xs = np.arange(0.05, sh[0] + 0.10, 0.01)
    ys = np.arange(sh[1] + 0.06, sh[1] - 0.22, -0.01)
    bt, bs = outline(B, xs, ys, zc=sh[2])
    gt, gs = outline(G, xs, ys, zc=sh[2])
    print(f"{path.stem} [{', '.join(p['name'] for p in g)}]  shoulder joint x {sh[0]*100:.1f} y {sh[1]*100:.1f}  neck y {nk[1]*100:.1f}")
    print("  TOP (y cm, rel. to the shoulder joint) by |x| cm:")
    for x, a, b in zip(xs, bt, gt):
        print(f"    x {x*100:5.1f}  body {100*(a-sh[1]):6.1f}  cloth {100*(b-sh[1]):6.1f}  standoff {100*(b-a):5.1f}")
    print("  SIDE (|x| cm) by y cm rel. to the shoulder joint:")
    for y, a, b in zip(ys, bs, gs):
        print(f"    y {100*(y-sh[1]):6.1f}  body {a*100:6.1f}  cloth {b*100:6.1f}  standoff {100*(b-a):5.1f}")


if __name__ == "__main__":
    main()
