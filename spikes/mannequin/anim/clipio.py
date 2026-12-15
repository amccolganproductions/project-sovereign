"""The clip file (format `sovereign-clip-1`, ANIM.md) -- one JSON per clip,
the same file for every body.

    rot[f][j]   ABSOLUTE local quaternion [x, y, z, w] of joint j in frame f
                (set node.rotation = value, exactly like a poses.json table)
    pelvis[f]   where the midpoint of the two hip sockets is, in LEG LENGTHS,
                from the figure's root on the floor: [x left, y up, z forward]
"""
from __future__ import annotations

import json
import pathlib

import numpy as np

from rig import JOINTS, continuous

FORMAT = "sovereign-clip-1"


def write(path, name, rot, pelvis, fps, loop, source, extra=None):
    rot = continuous(np.asarray(rot, dtype=np.float64))
    # w >= 0 on the first frame; later frames follow it (no flips mid-track)
    flip = rot[0, :, 3] < 0
    rot[:, flip] *= -1
    doc = {
        "format": FORMAT,
        "name": name,
        "fps": fps,
        "frames": int(rot.shape[0]),
        "duration": round(rot.shape[0] / fps if loop else (rot.shape[0] - 1) / fps, 5),
        "loop": bool(loop),
        "source": source,
        "joints": JOINTS,
        **(extra or {}),
        "rot": np.round(rot, 5).tolist(),
        "pelvis": np.round(np.asarray(pelvis, dtype=np.float64), 5).tolist(),
    }
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, separators=(",", ":")))
    return doc


def read(path):
    doc = json.loads(pathlib.Path(path).read_text())
    assert doc["format"] == FORMAT and doc["joints"] == JOINTS, path
    return doc, np.asarray(doc["rot"], dtype=np.float64), np.asarray(doc["pelvis"], dtype=np.float64)


def pose_rig(rig, rot, pelvis):
    """Play a clip's tracks on one body: world rotations and positions."""
    R, _ = rig.fk(rot)
    hips = rig.hips_from_pelvis(pelvis, R[:, rig.idx["hips"]])
    return rig.fk(rot, hips)


def write_index(out_dir):
    """index.json: what the viewer lists (name, loop, frames, source)."""
    out_dir = pathlib.Path(out_dir)
    items = []
    for p in sorted(out_dir.glob("*.json")):
        if p.name == "index.json" or p.name.startswith("_"):
            continue
        d = json.loads(p.read_text())
        if d.get("format") != FORMAT:
            continue
        items.append({k: d.get(k) for k in ("name", "loop", "frames", "fps", "duration", "source", "travel", "additive", "mood", "carriage", "arms_free", "arms", "note")
                      if d.get(k) is not None})
        items[-1]["file"] = p.name
    (out_dir / "index.json").write_text(json.dumps({"format": FORMAT, "clips": items}, indent=1))
    return items
