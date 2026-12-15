"""Stick-figure check: the SOURCE skeleton and OURS (read back from the clip
file, on the neutral body) drawn over each other, front and side, at evenly
spaced frames. Both are divided by their own leg length, so a correct
retarget shows two figures whose limbs are parallel everywhere.

    python -I anim/sticks.py Walk_Loop [more clips]   -> out/anim/sticks/<clip>.png

Grey = the pack's figure (65 bones, fingers and toes drawn), red = ours.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import retarget  # noqa: E402
import rig as rigmod  # noqa: E402
import ual  # noqa: E402

CELL = 300
N = 8


def draw(clip, out_dir):
    pack, loop, _ = retarget.CLIPS.get(clip, (None, "Loop" in clip, ""))
    if pack is None:
        pack = next(p for p, f in retarget.PACKS.items() if clip in ual.Source(f / f"{p}_Standard.glb").clips)
    src = ual.Source(retarget.PACKS[pack] / f"{pack}_Standard.glb")
    neutral = rigmod.neutral()
    rt = retarget.Retargeter(src, neutral, rigmod.load_poses()["a_pose"])
    _, sR, sP, _ = src.world(clip)
    doc, rot, pelvis = clipio.read(rigmod.OUT / f"{clip}.json")
    R, P = clipio.pose_rig(neutral, rot, pelvis)
    n = rot.shape[0]
    frames = [int(round(k * (n - 1) / (N - 1))) for k in range(N)]
    img = Image.new("RGB", (CELL * N, CELL * 2 + 20), (250, 248, 242))
    d = ImageDraw.Draw(img)
    scale = CELL / 2.6
    for col, f in enumerate(frames):
        for row, (ax, sign) in enumerate(((0, -1.0), (2, 1.0))):   # front (x mirrored: we face the viewer), side
            ox = col * CELL + CELL / 2
            oy = row * CELL + CELL - 24

            def pt(p, leg):
                return (ox + sign * p[ax] / leg * scale, oy - p[1] / leg * scale)

            d.line([(col * CELL + 8, oy), (col * CELL + CELL - 8, oy)], fill=(200, 196, 186), width=1)
            for j in range(len(src.names)):
                p = src.parents[j]
                if p >= 0:
                    d.line([pt(sP[f, p], rt.src_leg), pt(sP[f, j], rt.src_leg)], fill=(150, 150, 150), width=5)
            for j in range(len(neutral.names)):
                p = neutral.parents[j]
                if p >= 0:
                    d.line([pt(P[f, p], neutral.leg), pt(P[f, j], neutral.leg)], fill=(200, 30, 30), width=2)
            d.text((col * CELL + 6, row * CELL + 4), f"{'front' if row == 0 else 'side'}  f{f}  {f / doc['fps']:.2f}s", fill=(60, 60, 60))
    d.text((6, CELL * 2 + 4), f"{clip}: grey = {pack} source, red = ours (neutral body); both in leg lengths", fill=(60, 60, 60))
    out_dir.mkdir(parents=True, exist_ok=True)
    img.save(out_dir / f"{clip}.png")
    return out_dir / f"{clip}.png"


if __name__ == "__main__":
    for c in sys.argv[1:]:
        print(draw(c, rigmod.OUT / "sticks"))
