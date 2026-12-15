"""Face proofs: the same bodies in the raw hybrid head, the blank face and the
nose-mouth-brows face, front / three-quarter / side, close on the head.

    python proofs.py heads [tag]
"""
from __future__ import annotations

import sys

import numpy as np

import hybrid  # noqa: F401  (puts the spike folder on sys.path)
import mapping
import model
import render

FAT = mapping.FAT_DIRECTION


def proof_bodies():
    a = model.age_param
    stout_local = {k: 0.95 * v + 0.9 * v for k, v in FAT.items()}          # stout-fat + the solve's lever
    gaunt_local = {k: -0.9 * v - 0.6 * v for k, v in FAT.items()}
    chin = {"chin-prominent-incr": 1.0, "chin-width-incr": 1.0, "chin-bones-incr": 1.0,
            "chin-prognathism-incr": 1.0, "chin-height-incr": 1.0, "chin-jaw-drop-incr": 1.0}
    return [
        ("neutral adult", {"gender": 0.5, "age": a(28)}, {}, {}),
        ("child, 6, boy", {"gender": 0.0, "age": a(6)}, {}, {}),
        ("elder, 75, woman", {"gender": 1.0, "age": a(75)}, {"weight": 0.45}, {"head-age-incr": 0.5}),
        ("stout man", {"gender": 0.0, "age": a(40)}, {"weight": 1.3, "muscle": 0.4},
         {k: max(-1, min(1, v)) for k, v in stout_local.items()}),
        ("gaunt woman", {"gender": 1.0, "age": a(24)}, {"weight": -0.3, "muscle": 0.3},
         {k: max(-1, min(1, v)) for k, v in gaunt_local.items()}),
        ("chin + jaw pushed", {"gender": 0.0, "age": a(30)}, {}, chin),
    ]


COLUMNS = [(None, 0), ("blank", 0), ("blank", 40), ("blank", 90),
           ("nose_mouth", 0), ("nose_mouth", 40), ("nose_mouth", 90)]


def heads(tag="r2", columns=COLUMNS, bodies=None, res=(3500, 3000), below=0.25):
    R = model.Reference()
    rows, labels = [], []
    for name, person, pheno, local in (bodies or proof_bodies()):
        row, cache = [], {}
        for mode, y in columns:
            if mode not in cache:
                cache[mode] = R.build(person, pheno, local, face=mode)[0]
            V = cache[mode]
            row.append((V, render.crop_head(V, R.faces, below=below), y))
        rows.append(row)
        labels.append(name)
    cl = [f"{m or 'raw'} {y}deg" for m, y in columns]
    out = render.PREVIEW / f"heads_{tag}.png"
    render.grid(rows, out, res=res, labels=labels, col_labels=cl,
                title=f"studio heads {tag}: raw hybrid / blank / nose-mouth-brows")
    print(out)
    return out


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "heads"
    tag = sys.argv[2] if len(sys.argv) > 2 else "r1"
    if what == "heads":
        heads(tag)
