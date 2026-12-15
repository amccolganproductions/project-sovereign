"""Lane T experiment: how far out must the relaxed bind hold the upper arms
for the armpit fold not to close through the flank?

    python ship/tailor_bind_test.py <extra abduction deg> [...]

Bakes the neutral alone (bake_ship.bake_bodies, own solve cache) into
out/ship_tailor/bind_<deg>/ with relaxed.BIND_DELTA's upper arm raised
sideways by the extra degrees, and reports: crossing arm/torso triangle
pairs (shoulder_check.crossings) and their depth below the shoulder joints,
the skin overlap under the armpit (inner arm x minus flank x at 8-14 cm
below the joint), and the shoulder breadth (joint distance, bideltoid).
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import tailor_sheets as ts  # noqa: E402
import relaxed  # noqa: E402


def overlap(V, W, names, armw):
    S = W[names.index("upperarm.L")][:3, 3]
    out = []
    for dy in (-0.08, -0.10, -0.12, -0.14):
        m = (np.abs(V[:, 1] - (S[1] + dy)) < 0.006) & (V[:, 0] > 0.05) & (np.abs(V[:, 2] - S[2]) < 0.03)
        arm = m & (armw > 0.5)
        tor = m & (armw < 0.5)
        if arm.any() and tor.any():
            out.append(round(100 * float(V[tor, 0].max() - V[arm, 0].min()), 1))
    return out


def main():
    import bodies
    import bake_ship
    import shoulder_check as sc
    import apply as ship
    from garments import base
    for deg in [float(x) for x in sys.argv[1:]]:
        od = ts.TAILOR / f"bind_{deg:g}"
        od.mkdir(parents=True, exist_ok=True)
        relaxed.BIND_DELTA = {"upperarm": [("x", 3.0), ("z", deg)] if deg else [("x", 3.0)],
                              "forearm": [("x", 9.0), ("y", -35.0)], "hand": [("x", 4.0)]}
        old = ts.SB
        ts.SB = od
        try:
            bake_ship.bake_bodies(records=[bodies.NEUTRAL], out_dir=od, solver=ts.solver)
        finally:
            ts.SB = old
        c = np.load(od / "bodies_cache.npz")
        b = base.Body(c, 0)
        armw = b.weight("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")
        F = ship.FACES
        RN = ship.REGION_NAMES
        arm = np.nonzero((ship.REGION[F] == RN.index("arm")).all(1))[0]
        torso = np.nonzero((ship.REGION[F] == RN.index("torso")).all(1))[0]
        n, yh = sc.crossings(b.V, F, arm, torso)
        yj = b.joint("upperarm.L")[1]
        import tailor_measure as tm
        m = tm.shoulder_numbers(b)
        print(json.dumps({"deg": deg, "x_ings": n,
                          "x_cm_below": [round(100 * float(yj - yh.max()), 1), round(100 * float(yj - yh.min()), 1)] if n else [],
                          "overlap_cm (flank x - inner arm x, >0 = through)": overlap(b.V, b.worlds, b.names, armw),
                          "ua": round(100 * m["ua"], 1), "bideltoid": round(100 * m["bideltoid"], 1)}), flush=True)


if __name__ == "__main__":
    main()
