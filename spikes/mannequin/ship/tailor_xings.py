"""Lane T: arm/torso skin crossings of every body in a bake's rest pose
(shoulder_check.crossings), and how far below the shoulder joints they lie.

    python ship/tailor_xings.py [bodies_cache.npz ...]
"""
from __future__ import annotations

import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
os.environ.setdefault("MANNEQUIN_OUT", str(SPIKE / "out" / "ship_bake"))
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

from garments import base  # noqa: E402
import shoulder_check as sc  # noqa: E402
import apply as ship  # noqa: E402


def main():
    F = ship.FACES
    RN = ship.REGION_NAMES
    arm = np.nonzero((ship.REGION[F] == RN.index("arm")).all(1))[0]
    torso = np.nonzero((ship.REGION[F] == RN.index("torso")).all(1))[0]
    for p in sys.argv[1:] or [str(base.OUT / "bodies_cache.npz")]:
        c = np.load(p)
        for i, cid in enumerate(c["cids"]):
            b = base.Body(c, i)
            n, yh = sc.crossings(b.V, F, arm, torso)
            yj = b.joint("upperarm.L")[1]
            rng = f"{100 * (yj - yh.max()):.1f}..{100 * (yj - yh.min()):.1f} cm below" if n else ""
            print(f"{str(cid)[:24]:24s} arm/torso crossings {n:3d} {rng}")


if __name__ == "__main__":
    main()
