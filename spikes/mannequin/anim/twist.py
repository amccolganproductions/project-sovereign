"""How much each clip TWISTS the limbs about their own length, away from the
bind pose. Our rig has no twist joints (the bake folded upperarm02 / lowerarm02
/ upperleg02 into their parents), so the whole twist lands on one joint and
the skin wrings there: beyond ~60 degrees the elbow, wrist or shoulder reads
as a wrung cloth ("candy wrapper").

    python anim/twist.py        -> prints per clip the largest twist per joint, writes out/anim/_twist_report.json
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

JOINTS = ["upperarm.L", "forearm.L", "hand.L", "upperarm.R", "forearm.R", "hand.R", "thigh.L", "shin.L", "thigh.R", "shin.R", "neck", "head"]


def twist_deg(rig, rot, joint):
    """Swing-twist: the part of (rest^-1 . q) that turns about the bone."""
    j = rig.idx[joint]
    child = rigmod.CHILD.get(joint)
    if child is not None:
        axis = rigmod.unit(rig.local_t[rig.idx[child]])        # the bone, in this joint's frame
    else:
        axis = np.array([0.0, 1.0, 0.0])                        # hand: its own long axis (Anny's frames: +Y)
    R0 = rigmod.quats_to_mats(rig.rest_q[j])
    rel = np.einsum("ji,njk->nik", R0, rigmod.quats_to_mats(rot[:, j]))
    q = rigmod.mats_to_quats(rel)
    proj = q[:, :3] @ axis
    return np.degrees(2 * np.arctan2(proj, q[:, 3]))


def main():
    rig = rigmod.neutral()
    index = json.loads((rigmod.OUT / "index.json").read_text())["clips"]
    report = {}
    for c in index:
        doc, rot, _ = clipio.read(rigmod.OUT / c["file"])
        if doc.get("additive"):
            continue
        row = {}
        for jn in JOINTS:
            t = twist_deg(rig, rot, jn)
            t = (t + 180) % 360 - 180
            k = int(np.argmax(np.abs(t)))
            row[jn] = (round(float(t[k]), 0), k)
        report[c["name"]] = row
        worst = sorted(row.items(), key=lambda kv: -abs(kv[1][0]))[:3]
        print(f"{c['name']:22s} " + "  ".join(f"{j} {v[0]:+.0f} deg @f{v[1]}" for j, v in worst))
    (rigmod.OUT / "_twist_report.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
