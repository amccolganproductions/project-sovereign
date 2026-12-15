"""Test poses, authored ONCE on the neutral body and applied unchanged to every
soul -- the demonstration that one pose table fits all bodies.

A pose is a table of ABSOLUTE local rotations: {joint name: glTF quaternion
(x, y, z, w)} that REPLACES that joint node's `rotation`. Joints not in the
table keep their rest rotation. The rest local rotations are the same on every
body (shared frames), so absolute and delta forms are interchangeable.

Authoring is by aim goals, solved top-down on the neutral: "point this limb
along this body-space direction" with the smallest rotation, or "keep this
bone's rest world orientation" (feet flat, hands in line).

    python poses.py      # writes out/poses.json from out/body_neutral.glb
"""
from __future__ import annotations

import json
import pathlib

import numpy as np

import glb
from common import OUT

# the limb vector of a joint runs from its head to this child's head
LIMB_CHILD = {
    "hips": "spine_lower", "spine_lower": "spine_mid", "spine_mid": "chest",
    "chest": "neck", "neck": "head",
    "clavicle.L": "upperarm.L", "upperarm.L": "forearm.L", "forearm.L": "hand.L",
    "clavicle.R": "upperarm.R", "upperarm.R": "forearm.R", "forearm.R": "hand.R",
    "thigh.L": "shin.L", "shin.L": "foot.L", "thigh.R": "shin.R", "shin.R": "foot.R",
}


def _mirror(goals):
    out = {}
    for j, g in goals.items():
        out[j] = g
        if j.endswith(".L"):
            r = j[:-2] + ".R"
            if isinstance(g, str):
                out[r] = g
            else:
                out[r] = (-g[0], g[1], g[2])
    return out


# body space = the glTF frame of a figure standing at the origin: +X its left,
# +Y up, +Z forward.
POSE_GOALS = {
    "arms_down": _mirror({
        "upperarm.L": (0.16, -1.0, 0.02),
        "forearm.L": (0.10, -1.0, 0.16),
        "hand.L": "keep_world_of_forearm",
    }),
    "seated": _mirror({
        "thigh.L": (0.10, 0.02, 1.0),
        "shin.L": (0.02, -1.0, 0.04),
        "foot.L": "keep_world",
        "upperarm.L": (0.14, -0.86, 0.45),
        "forearm.L": (0.02, -0.28, 1.0),
        "hand.L": "keep_world_of_forearm",
    }),
}


def _arc(a, b):
    """Smallest rotation matrix taking unit a to unit b."""
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -0.9999:
        axis = np.cross(a, [1, 0, 0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0, 1, 0])
        return glb.quat_to_mat(glb.axis_angle_quat(axis, 180))
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K / (1 + c)


def solve_pose(skin, goals):
    names, parents = skin["names"], skin["parents"]
    idx = {n: i for i, n in enumerate(names)}
    rest_W = glb.pose_worlds(skin)
    local_R = {n: glb.quat_to_mat(skin["local"][i][1]) for i, n in enumerate(names)}
    order = sorted(range(len(names)), key=lambda i: glb._depth(parents, i))
    posed_R = {}
    out = {}
    for i in order:
        n = names[i]
        pR = np.eye(3) if parents[i] < 0 else posed_R[names[parents[i]]]
        cur = pR @ local_R[n]
        g = goals.get(n)
        if g == "keep_world":
            cur = rest_W[i][:3, :3]
        elif g == "keep_world_of_forearm":
            # the hand keeps its rest relation to the forearm
            pass
        elif g is not None:
            child = LIMB_CHILD[n]
            limb_local = np.linalg.inv(rest_W[i]) @ np.r_[rest_W[idx[child]][:3, 3], 1.0]
            d = cur @ limb_local[:3]
            cur = _arc(d, np.asarray(g, dtype=float)) @ cur
        posed_R[n] = cur
        if g is not None:
            out[n] = glb.mat_to_quat(pR.T @ cur)
    return out


def main():
    _, _, skin = glb.load_parts(OUT / "body_neutral.glb")
    poses = {"_doc": "absolute LOCAL rotations, glTF quaternion order [x, y, z, w]; "
                     "set node.rotation = value; joints not listed keep their rest rotation. "
                     "Authored on body_neutral.glb by aim goals (poses.py)."}
    # the rest (A-pose) locals: identical on every body (shared frames), so a
    # new pose is rest[j] * delta(local axis, angle) -- see CONTRACT.md
    poses["rest"] = {n: [round(float(x), 6) for x in skin["local"][i][1]]
                     for i, n in enumerate(skin["names"])}
    rp = OUT / "rest_pose.json"
    if rp.exists():
        # the ship bake's relaxed-standing rest (ship/relaxed.py): every limb
        # keeps the A-pose bake's world orientation in each table, so the
        # viewer's deltas on top give the same world poses from the new rest
        import sys
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "ship"))
        import relaxed
        tables = relaxed.relaxed_tables(json.loads(rp.read_text()), skin)
        poses["_doc"] += (" Rest = relaxed standing (ship/relaxed.py, rest_pose.json): these tables "
                          "re-express the A-pose bake's world poses on the new rest.")
    else:
        tables = {name: solve_pose(skin, goals) for name, goals in POSE_GOALS.items()}
    for name, q in tables.items():
        poses[name] = {k: [round(float(x), 6) for x in v] for k, v in q.items()}
    (OUT / "poses.json").write_text(json.dumps(poses, indent=1))
    print("wrote", OUT / "poses.json", [k for k in poses if not k.startswith("_")])


if __name__ == "__main__":
    main()
