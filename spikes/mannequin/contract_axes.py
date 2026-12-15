"""Measure, from body_neutral.glb, what each joint's local axes DO -- the table
in CONTRACT.md is pasted from this script's output, not written from memory.

For every joint: rotate by +30 degrees about its local +X, +Y, +Z (a delta
post-multiplied onto the rest rotation, i.e. about the joint's OWN axes) and
report where the limb goes, in body terms. Also checks, across all nine
bodies, how well one absolute pose table agrees: the spread of each posed limb
direction.

    python contract_axes.py   # prints a markdown table, writes out/axes.json
"""
from __future__ import annotations

import json

import numpy as np

import glb
from common import OUT
from poses import LIMB_CHILD

WORDS = {0: ("left", "right"), 1: ("up", "down"), 2: ("forward", "back")}


def describe(d):
    """Body-space change vector -> words, largest components first."""
    parts = []
    for k in np.argsort(-np.abs(d)):
        if abs(d[k]) < 0.25 * np.abs(d).max() or abs(d[k]) < 0.05:
            continue
        parts.append(WORDS[k][0 if d[k] > 0 else 1])
    return "+".join(parts) or "-"


def limb_vector(skin, parts, W, i):
    n = skin["names"][i]
    idx = {nm: k for k, nm in enumerate(skin["names"])}
    if n == "hips":
        return W[idx["chest"]][:3, 3] - W[i][:3, 3], "hips->chest"
    if n in LIMB_CHILD:
        return W[idx[LIMB_CHILD[n]]][:3, 3] - W[i][:3, 3], "limb"
    if n == "head":
        return np.array([0.0, 0.0, 1.0]), "face (+Z)"
    if n == "root":
        return np.array([0.0, 0.0, 1.0]), "facing (+Z)"
    body = parts[0]
    w = np.zeros(len(body["positions"]))
    for k in range(4):
        w += body["weights"][:, k] * (body["joints"][:, k] == i)
    c = (body["positions"] * w[:, None]).sum(0) / max(w.sum(), 1e-9)
    return c - W[i][:3, 3], "centroid of its skin"


def main():
    js, parts, skin = glb.load_parts(OUT / "body_neutral.glb")
    W = glb.pose_worlds(skin)
    rows = []
    for i, n in enumerate(skin["names"]):
        v, what = limb_vector(skin, parts, W, i)
        v = v / np.linalg.norm(v)
        R = W[i][:3, :3]
        v_local = R.T @ v
        axes = {}
        for k, ax in enumerate("XYZ"):
            e = np.zeros(3)
            e[k] = 1
            Rd = glb.quat_to_mat(glb.axis_angle_quat(e, 30))
            v2 = R @ Rd @ v_local
            along = abs(float(np.dot(R[:, k], v)))
            axes[ax] = {"body_dir": [round(float(x), 2) for x in R[:, k]],
                        "plus30": "twist" if along > 0.85 else describe(v2 - v)}
        rows.append({"joint": n, "parent": skin["names"][skin["parents"][i]] if skin["parents"][i] >= 0 else None,
                     "measured_on": what, "rest_local_quat_neutral": [round(float(x), 5) for x in skin["local"][i][1]],
                     "axes": axes})
    # how well one absolute table agrees across bodies: spread of posed limbs
    souls = json.loads((OUT / "souls.json").read_text(encoding="utf-8"))
    poses = json.loads((OUT / "poses.json").read_text())
    spread = {}
    for pose in ("arms_down", "seated"):
        dirs = {}
        for s in souls:
            _, p2, sk = glb.load_parts(OUT / f"body_{s['cid']}.glb")
            Wp = glb.pose_worlds(sk, {k: np.array(v) for k, v in poses[pose].items()})
            idx = {nm: k for k, nm in enumerate(sk["names"])}
            for j, c in LIMB_CHILD.items():
                d = Wp[idx[c]][:3, 3] - Wp[idx[j]][:3, 3]
                dirs.setdefault(j, []).append(d / np.linalg.norm(d))
        spread[pose] = {j: round(float(np.degrees(max(np.arccos(np.clip(np.dot(a, b), -1, 1))
                                                     for a in d for b in d))), 1)
                        for j, d in dirs.items() if j in poses[pose]}
    (OUT / "axes.json").write_text(json.dumps({"joints": rows, "pose_spread_deg": spread}, indent=1))
    print("| joint | parent | local +X (body dir) -> +30 deg | local +Y -> +30 deg | local +Z -> +30 deg |")
    print("|---|---|---|---|---|")
    for r in rows:
        cells = [f"({', '.join(f'{x:+.2f}' for x in r['axes'][a]['body_dir'])}) {r['axes'][a]['plus30']}"
                 for a in "XYZ"]
        print(f"| `{r['joint']}` | {r['parent'] or '-'} | " + " | ".join(cells) + " |")
    print("\nmax angle between any two bodies' posed limb, same absolute table:")
    for pose, d in spread.items():
        print(" ", pose, d)


if __name__ == "__main__":
    main()
