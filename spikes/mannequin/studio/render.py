"""Preview renders for the studio lane (Blender, headless, via the spike's
blender_render.py): a grid of meshes laid out in one scene and shot by one
orthographic front camera, each mesh turned about its own vertical axis to
show front / three-quarter / side. Labels are drawn on afterwards with PIL."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
import common  # noqa: E402
import glb  # noqa: E402

PREVIEW = HERE / "out" / "preview"
PREVIEW.mkdir(parents=True, exist_ok=True)


def vertex_normals(V, F):
    n = np.zeros_like(V)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def yaw(V, deg, cx=0.0, cz=0.0):
    t = np.radians(deg)
    R = np.array([[np.cos(t), 0, np.sin(t)], [0, 1, 0], [-np.sin(t), 0, np.cos(t)]])
    P = V - [cx, 0, cz]
    return P @ R.T + [cx, 0, cz]


def crop_head(V, F, below=0.30):
    """Faces within `below` metres of the crown (head, neck, top of shoulders)."""
    top = V[:, 1].max()
    keep = (V[F][:, :, 1] > top - below).all(axis=1)
    return F[keep]


def grid(cells, out_png, res=(2400, 1600), gap=0.04, labels=None, title=None, col_labels=None, row_gap=None):
    """cells: rows of (V, F, yaw_deg) (glTF frame; V in metres); None = empty.
    Writes one GLB with every mesh placed, renders it, labels it."""
    placed = []
    widths, heights = [], []
    for row in cells:
        for c in row:
            if c is None:
                continue
            V, F, y = c
            used = np.unique(F)
            cx, cz = V[used, 0].mean(), V[used, 2].mean()
            Vr = yaw(V, y, cx, cz)
            widths.append(np.ptp(Vr[used, 0]))
            heights.append(np.ptp(Vr[used, 1]))
    # rows sit well apart: the key light comes from above, and a row too close
    # casts the neck of the head above onto the crown below (a dark notch)
    cw, ch = max(widths) + gap, max(heights) + (row_gap if row_gap is not None else 0.5 * max(heights))
    parts = []
    allP = []
    for r, row in enumerate(cells):
        for k, c in enumerate(row):
            if c is None:
                continue
            V, F, y = c
            used = np.unique(F)
            cx, cz = V[used, 0].mean(), V[used, 2].mean()
            Vr = yaw(V, y, cx, cz)
            Vr = Vr - [Vr[used, 0].mean(), Vr[used, 1].min(), 0] + [k * cw, -r * ch, 0]
            N = vertex_normals(Vr, F)
            col = np.tile([0.0, 1.0, 0.0, 1.0], (len(Vr), 1))
            parts.append({"name": "body", "positions": Vr, "normals": N, "colors": col,
                          "indices": F, "extras": {"part": "body"}})
            allP.append(Vr[used])
    P = np.concatenate(allP)
    lo, hi = P.min(axis=0), P.max(axis=0)
    cxy = 0.5 * (lo + hi)
    aspect = res[0] / res[1]
    w, h = hi[0] - lo[0], hi[1] - lo[1]
    scale = 1.04 * max(w, h * aspect)
    path = out_png.with_suffix(".glb")
    glb.write_glb(path, parts, None, {}, skinned=False)
    job = {"items": [{"glb": str(path)}], "res": list(res), "mode": "shade",
           "views": [{"out": str(out_png), "dir": [0, 0, 1], "target": [float(cxy[0]), float(cxy[1]), 0.0],
                      "ortho_scale": float(scale)}]}
    jp = out_png.with_suffix(".json")
    jp.write_text(json.dumps(job))
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P", str(SPIKE / "blender_render.py"),
                        "--", str(jp)], capture_output=True, text=True, timeout=1800)
    if "RENDERED" not in r.stdout:
        raise SystemExit(r.stdout[-3000:] + r.stderr[-3000:])
    if labels or title or col_labels:
        from PIL import Image, ImageDraw, ImageFont
        im = Image.open(out_png).convert("RGB")
        dr = ImageDraw.Draw(im)
        try:
            font = ImageFont.truetype("arial.ttf", 22)
        except OSError:
            font = ImageFont.load_default()
        px = res[0] / scale

        def to_px(x, y):
            return (res[0] / 2 + (x - cxy[0]) * px, res[1] / 2 - (y - cxy[1]) * px)

        if labels:
            for r_, lab in enumerate(labels):
                x, y = to_px(-0.5 * cw + 0.005, -r_ * ch + max(heights) + 0.02)
                dr.text((max(x, 4), max(y, 4)), lab, fill=(20, 20, 20), font=font)
        if col_labels:
            for k, lab in enumerate(col_labels):
                x, y = to_px(k * cw - 0.3 * cw, max(heights) + 0.06)
                dr.text((max(x, 4), max(y - 26, 4)), lab, fill=(20, 20, 60), font=font)
        if title:
            dr.text((8, res[1] - 30), title, fill=(0, 0, 0), font=font)
        im.save(out_png)
    return out_png
