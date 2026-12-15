"""Garment over garment: an opaque outer layer drops the faces of the layers
under it that it covers -- MakeHuman's delete_verts, applied one layer further
out than the body's hide mask (fit.hide_mask) -- by containment only, see
covered().

Why: a lady's cotehardie over her kirtle, a jupon over a hauberk. The two are
fitted >= 8 mm apart in the rest pose, but when the figure SITS, linear blend
skinning folds the lap and the inner skirt comes out through the outer one
(its faces are baked almost black, being covered, so it shows as dark
patches). Faces that are covered in the rest pose are never seen from a game
camera, so they are dropped: nothing left to poke through, and a thousand
fewer triangles per layered figure.

OPT-IN, per garment module: only a garment whose module sets
`COVERS_UNDER = True` hides what is under it -- every part with a lower
LAYER -- (so the framework's own kirtle / cote / mantle files are
unchanged). `COVERS_UNDER = ("hose",)` names the garments it covers
whatever their layer: boots and shoes share the hose's LAYER 0 (footwear.py
says why), and a stout calf's hose came out through the boot shaft. The
body's hide mask is computed first, against the full garments, so dropping
an under-layer's faces never uncovers skin.
"""
from __future__ import annotations

import numpy as np

from . import base
from . import fit as gfit


def covered(qV, qF, p, reach=0.10, near=0.03, open_margin=0.04):
    """Vertices of an under-layer (qV, qF) that the garment part `p` covers:
    INSIDE it (or within 3 mm of its surface) and within `reach` of it, or
    within `near` of it either side -- in both cases at least `open_margin`
    from any of p's openings. Grown one ring where well clear of openings.

    Not fit.hide_mask's sight-line test: under a skirt, BETWEEN the legs, that
    test calls a boot's inner side unseen (every upward ray meets the skirt,
    every level one the other boot) and dropped diamond-shaped holes in the
    boots. Only containment is safe one garment over another."""
    Pg, Fg = p["positions"], p["indices"]
    f, bc, q, d = base.closest_points(qV, Pg, Fg)
    bd = gfit._boundary_distance(Pg, Fg)
    bq = (bc * bd[Fg[f]]).sum(1)
    Ng = base.vertex_normals(Pg, Fg)
    ng = (bc[:, :, None] * Ng[Fg[f]]).sum(1)
    sd = ((qV - q) * ng).sum(1)                 # > 0: outside p
    a = (((sd < 0.003) & (d < reach)) | (d < near)) & (bq > open_margin)
    E = base.mesh_edges(qF)
    grow = a.copy()
    grow[E[a[E[:, 0]], 1]] = True
    grow[E[a[E[:, 1]], 0]] = True
    return a | (grow & (bq > open_margin + 0.02))


# upperarm, forearm, hand (L 8-10, R 12-14) in the GLB's 21 joints (CONTRACT.md)
ARM_JOINT_IDS = (8, 9, 10, 12, 13, 14)


def _dense(part, n_j):
    W = np.zeros((len(part["positions"]), n_j))
    np.add.at(W, (np.repeat(np.arange(len(W)), part["joints"].shape[1]), np.asarray(part["joints"]).ravel()),
              np.asarray(part["weights"]).ravel())
    return W


def moves_with(q, p, differ=0.5):
    """Per vertex of the under-layer q: is it carried by the same bones as
    the cover p is where p lies closest to it?  Covered in the REST pose is
    only 'never seen' if the two stay together when the figure moves. With
    relaxed standing as the rest pose the arms hang against the trunk, and a
    shirt's sleeve lay within covered()'s 3 cm of the overtunic's flank: its
    faces were dropped, and the first time the arm lifted the sleeve came out
    in shards with the bare forearm in it (seen in the Fit Studio's gesturing
    pose, 2026-11-11). Judged on the ARMS' share of the weight alone: an arm
    is what leaves the trunk; hose under a skirt and a kirtle under a
    cotehardie fold together when the figure sits, which is the case
    drop_covered exists for. Half the weight apart = not covered."""
    n_j = max(int(max(np.asarray(q["joints"]).max(), np.asarray(p["joints"]).max())) + 1, 21)
    arm = list(ARM_JOINT_IDS)
    aq = _dense(q, n_j)[:, arm].sum(1)
    Wp = _dense(p, n_j)[:, arm].sum(1)
    f, bc, _, _ = base.closest_points(q["positions"], p["positions"], p["indices"])
    ac = (bc * Wp[p["indices"][f]]).sum(1)
    return np.abs(aq - ac) < differ


def drop_covered(gparts):
    """gparts: fit.fit()'s parts, in layer order. Returns them with each
    lower part's covered faces removed (indices only; vertices are kept, like
    the body's)."""
    from . import REGISTRY
    out = [dict(p) for p in gparts]
    for i, p in enumerate(out):
        mod = REGISTRY.get(p["name"].split(":", 1)[1])
        cov = getattr(mod, "COVERS_UNDER", False)
        if not (p["opaque"] and cov):
            continue
        for j, q in enumerate(out):
            if j == i or len(q["indices"]) == 0:
                continue
            if cov is True:
                if q["layer"] >= p["layer"]:
                    continue
            elif q["name"].split(":", 1)[1] not in cov and \
                    getattr(REGISTRY.get(q["name"].split(":", 1)[1]), "COVERED_AS", None) not in cov:
                # (2026-12-10 lane P5: a module's COVERED_AS = "hose" -- the loose
                # trousers, the leg wraps -- is covered wherever the hose would be)
                continue
            hidden = covered(q["positions"], q["indices"], p) & moves_with(q, p)
            q["indices"] = q["indices"][~hidden[q["indices"]].all(axis=1)]
    return out
