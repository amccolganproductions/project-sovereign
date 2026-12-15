"""Lane T diagnostic: does an authored garment stay on its own skin at the
armpit? For each garment binding (neutral), counts vertices whose ZONE says
torso but whose closest skin is the arm (and the reverse), and vertices
standing more than 2.5 cm off the skin within 15 cm of an armpit (webbing).

    python ship/tailor_crease.py key [key ...]      (binding keys in out/ship_bake/garments/)
"""
from __future__ import annotations

import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
os.environ.setdefault("MANNEQUIN_OUT", str(SPIKE / "out" / "ship_bake"))
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402

from garments import base  # noqa: E402


def main():
    n = base.load_bodies()["neutral"]
    armw_body = n.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")
    for key in sys.argv[1:]:
        b = base.load_binding(key)
        V = b["neutral_V"]
        used = np.zeros(len(V), bool)
        used[b["faces"].ravel()] = True
        f, bc, q, d = base.closest_points(V, n.V, n.F)
        aw = (bc * armw_body[n.F[f]]).sum(1)
        near = np.zeros(len(V), bool)
        for s in ("L", "R"):
            S = n.joint(f"upperarm.{s}")
            near |= np.linalg.norm(V - (S - [0, 0.08, 0]), axis=1) < 0.15
        bod = (b["zone"] == base.Z_BODICE) & used & near
        slv = (b["zone"] == base.Z_SLEEVE) & used & near
        print(f"{key:40s} bodice-on-arm {(bod & (aw > 0.6)).sum():4d} / {bod.sum():4d}   "
              f"sleeve-on-torso {(slv & (aw < 0.4)).sum():4d} / {slv.sum():4d}   "
              f"web (>2.5 cm off) {((d > 0.025) & near & used).sum():4d}")


if __name__ == "__main__":
    main()
