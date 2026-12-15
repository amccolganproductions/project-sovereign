"""Side-by-side Blender renders of static (already posed) GLBs, one camera for
the whole row, framed on a height band -- the before/after sheets of the
shoulders lane (ship/relaxed.py).

    import render_pairs as rp
    rp.render_row(paths, out_prefix, views=("front", "threequarter", "back"),
                  band=(0.62, 0.92))      # fraction of the tallest figure's height

Each figure is placed along x (gap between bounding boxes) so a pair of the
same body sits side by side; the camera is orthographic, its scale fitted to
the band (or to the full figure with band=None).
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402

import common  # noqa: E402
import glb  # noqa: E402

VIEWS = {"front": [0, 0, 1], "back": [0, 0, -1], "side": [1, 0, 0],
         "threequarter": [0.72, 0.22, 0.66], "threequarter_r": [-0.72, 0.22, 0.66],
         "threequarter_high": [0.55, 0.9, 0.75]}


def _extent(p):
    _, parts, _ = glb.load_parts(p)
    P = np.concatenate([q["positions"] for q in parts])
    return P.min(0), P.max(0)


def render_row(paths, out_prefix, views=("front", "threequarter", "back"), band=(0.62, 0.92),
               gap=0.12, px_per_m=1400, max_w=4200, labels=None, width=None, height=None):
    """width / height (m): force the framed width and the figure height the
    band is taken of (so separate renders of different figures share one
    scale)."""
    paths = [pathlib.Path(p) for p in paths]
    ext = [_extent(p) for p in paths]
    widths = [hi[0] - lo[0] for lo, hi in ext]
    H = height or max(hi[1] for _, hi in ext)
    total = width or (sum(widths) + gap * (len(paths) - 1))
    items, c = [], -total / 2
    for p, (lo, hi), w in zip(paths, ext, widths):
        items.append({"glb": str(p), "x": float(c + w / 2 - 0.5 * (lo[0] + hi[0]))})
        c += w + gap
    if band is None:
        y0, y1 = 0.0, H
    else:
        y0, y1 = band[0] * H, band[1] * H
    hgt = (y1 - y0) * 1.08
    wid = total * 1.05
    res_w = int(min(max_w, wid * px_per_m * (0.9 if band else 0.35)))
    res_h = int(res_w * hgt / wid)
    if res_h > 2600:
        res_w, res_h = int(res_w * 2600 / res_h), 2600
    # Blender's ortho_scale spans the LARGER image dimension
    scale = max(wid, hgt * res_w / res_h) if res_w >= res_h else max(hgt, wid * res_h / res_w)
    out = pathlib.Path(out_prefix)
    out.parent.mkdir(parents=True, exist_ok=True)
    def view(v):
        d = {"out": str(out.parent / f"{out.name}_{v}.png"), "dir": VIEWS[v]}
        if band is not None:
            d.update(target=[0.0, 0.5 * (y0 + y1), 0.0], ortho_scale=float(scale))
        # band=None: blender_render frames the projected bounds of the whole row
        return d
    job = {"items": items, "res": [res_w, res_h], "mode": "shade", "views": [view(v) for v in views]}
    jp = out.parent / f"job_{out.name}.json"
    jp.write_text(json.dumps(job, indent=1))
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P", str(SPIKE / "blender_render.py"),
                        "--", str(jp)], capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
    done = [l.split(" ", 1)[1] for l in r.stdout.splitlines() if l.startswith("RENDERED")]
    if len(done) != len(views):
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit(f"blender job {out.name} failed")
    return done


def stitch(pngs, out, height=900, gap=24, labels=None, bg=(158, 161, 168), per_row=4):
    """Images in rows of `per_row`, each scaled to `height` px, with optional
    captions above each."""
    from PIL import Image, ImageDraw
    ims = [Image.open(p).convert("RGB") for p in pngs]
    ims = [im.resize((max(1, round(im.width * height / im.height)), height)) for im in ims]
    cap = 30 if labels else 0
    rows = [ims[i:i + per_row] for i in range(0, len(ims), per_row)]
    W = max(sum(im.width for im in r) + gap * (len(r) - 1) for r in rows)
    sheet = Image.new("RGB", (W, len(rows) * (height + cap + gap)), bg)
    d = ImageDraw.Draw(sheet)
    k = 0
    for ri, r in enumerate(rows):
        x, y = 0, ri * (height + cap + gap)
        for im in r:
            sheet.paste(im, (x, y + cap))
            if labels:
                d.text((x + 8, y + 8), labels[k], fill=(20, 20, 20))
            x += im.width + gap
            k += 1
    sheet.save(out)
    return str(out)
