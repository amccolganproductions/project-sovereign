"""Lane T: shoulder measurements of bodies (bare) and of a garment's shoulder.

    python ship/tailor_measure.py [cache.npz ...]

Per body in the rest pose: distance between the upper-arm joints, the
bideltoid breadth (widest span 0-12 cm under the joints, hands excluded), the
drop from the base of the neck to the shoulder point (the highest skin point
over each upper-arm joint), and the shoulder slope in degrees.
"""
from __future__ import annotations

import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
os.environ.setdefault("MANNEQUIN_OUT", str(SPIKE / "out" / "ship_bake"))
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402

from garments import base  # noqa: E402


def shoulder_numbers(b):
    sL, sR = b.joint("upperarm.L"), b.joint("upperarm.R")
    neck = b.joint("neck")
    V = b.V
    hand = b.region([("hand.L", "hand.R")])
    yj = 0.5 * (sL[1] + sR[1])
    sel = (V[:, 1] < yj + 0.03) & (V[:, 1] > yj - 0.12) & ~hand
    bidelt = V[sel, 0].max() - V[sel, 0].min()
    out = {"ua": np.linalg.norm(sL - sR), "bideltoid": bidelt}
    # shoulder point: highest skin within 2.5 cm (x,z) of the joint
    pts = []
    for s in (sL, sR):
        m = np.linalg.norm(V[:, [0, 2]] - s[[0, 2]], axis=1) < 0.025
        pts.append(V[m][np.argmax(V[m, 1])])
    # base of the neck: the neck surface where the side of the neck meets the
    # trapezius: the skin at x = +-(neck half width) ... take the highest
    # torso point at |x| = 0.06 in the joint's z-plane
    m = (np.abs(np.abs(V[:, 0]) - 0.06) < 0.006) & (np.abs(V[:, 2] - neck[2]) < 0.02) & (V[:, 1] < neck[1] + 0.03)
    nb = V[m, 1].max() if m.any() else np.nan
    sp = 0.5 * (pts[0][1] + pts[1][1])
    out["acromion_x"] = 0.5 * (pts[0][0] - pts[1][0])
    out["drop"] = nb - sp
    out["slope_deg"] = np.degrees(np.arctan2(nb - sp, out["acromion_x"] - 0.06))
    return out


def main():
    paths = sys.argv[1:] or [str(base.OUT / "bodies_cache.npz")]
    for p in paths:
        c = np.load(p)
        for i, cid in enumerate(c["cids"]):
            b = base.Body(c, i)
            n = shoulder_numbers(b)
            print(f"{str(cid)[:22]:22s} h {b.height*100:5.1f}  ua {n['ua']*100:5.1f}  bidelt {n['bideltoid']*100:5.1f}"
                  f"  acromion x {n['acromion_x']*100:5.1f}  drop {n['drop']*100:5.1f}  slope {n['slope_deg']:5.1f}")


if __name__ == "__main__":
    main()
