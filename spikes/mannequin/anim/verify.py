"""Numbers for the findings: how the SAME clip file sits on every baked body.

    python anim/verify.py            # every travelling clip + the floor contact of all clips

FOOT SLIDE. A walk is played in place and the figure is moved by the clip's
`travel` (leg lengths per loop) times the body's own leg length. While a foot
is down, the BALL of the foot should not move over the floor: the source foot
rolls over its ball joint, and our rigid foot is turned about the same place.
The ball is one point of the sole (two thirds of the way from heel to toe, at
sole level, riding the foot joint rigidly). While it is within 1.5 cm of its
lowest height in the clip the foot counts as planted, and the distance it
travels over the floor is added up. Reported per body: speed, step length,
centimetres slid per step, and the share of a step. A second figure, "on the
floor", counts only the frames the ball is within 0.5 cm of its lowest: a walk
with a low, flat step (the carriage walks) keeps the ball under 1.5 cm for the
first frames of the SWING, and the first figure then counts the foot leaving
the floor as sliding. (The toe tip is NOT used:
with no toe joint it dips under the floor at push-off -- see the sole numbers
in _retarget_report.json -- and moves as the foot turns.)
"""
from __future__ import annotations

import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import rig as rigmod  # noqa: E402


def slide(body, doc, rot, pelvis, tol=0.015):
    n = rot.shape[0]
    dur = n / doc["fps"]
    tz = doc["travel"][1] * body.leg
    R, P = clipio.pose_rig(body, rot, pelvis)
    t = np.arange(n + 1) / doc["fps"]
    out = {}
    total = 0.0
    for s in "LR":
        j = body.idx[f"foot.{s}"]
        loc = body.sole_local(s)
        rest = loc @ body.rest_R[j].T + body.rest_P[j]
        z0, z1 = rest[:, 2].min(), rest[:, 2].max()
        pick = (rest[:, 2] > z0 + 0.60 * (z1 - z0)) & (rest[:, 2] < z0 + 0.74 * (z1 - z0)) & (rest[:, 1] < rest[:, 1].min() + 0.012)
        ball = loc[pick].mean(axis=0)
        # the ball's world position, loop closed, travel added
        W = np.einsum("nab,b->na", R[:, j], ball) + P[:, j]
        W = np.concatenate([W, W[:1]], axis=0)
        W[:, 2] += (tz / dur) * t
        low = W[:-1, 1]
        floor = low.min()
        d = 0.0
        frames = 0
        for f in range(n):
            if low[f] <= floor + tol and W[f + 1, 1] <= floor + tol:
                d += float(np.linalg.norm(W[f + 1, [0, 2]] - W[f, [0, 2]]))
                frames += 1
        out[s] = (d, frames / n)
        total += d
    step = tz / 2
    return dict(speed=tz / dur, step=step, slide_cm=100 * total / 2, share=(total / 2) / step,
                planted=(out["L"][1] + out["R"][1]) / 2)


def main():
    out = rigmod.OUT
    people = [("neutral", rigmod.neutral())] + [(s["category"], b) for s, b in rigmod.bodies().values() if s["category"] != "neutral"]
    index = json.loads((out / "index.json").read_text())["clips"]
    report = {}
    print("FOOT SLIDE (per step) of the travelling clips")
    for c in index:
        if not c.get("travel") or not c["loop"]:
            continue
        doc, rot, pelvis = clipio.read(out / c["file"])
        row = {}
        for label, body in people:
            row[label] = slide(body, doc, rot, pelvis)
            row[label]["floor_cm"] = slide(body, doc, rot, pelvis, tol=0.005)["slide_cm"]
        report[c["name"]] = row
        print(f"  {c['name']}")
        for label, r in row.items():
            print(f"    {label:15s} leg {dict(people)[label].leg:.3f} m  speed {r['speed']:.2f} m/s  step {100 * r['step']:.0f} cm  "
                  f"slide {r['slide_cm']:.1f} cm/step ({r['share']:.0%})  planted {r['planted']:.0%} of the loop"
                  f"  | on the floor {r['floor_cm']:.1f} cm")
    (out / "_slide_report.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
